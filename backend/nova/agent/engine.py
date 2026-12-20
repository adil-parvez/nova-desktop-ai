"""Agent orchestration: plan -> (choose action -> validate -> approve -> execute -> observe)* -> report."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from nova.agent.focus import (
    INFO_TOOLS,
    PlanTracker,
    is_form_task,
    repair_plan,
    task_kinds,
    tools_for,
)
from nova.agent.prompts import (
    ACTOR_SYSTEM,
    PLANNER_SYSTEM,
    actor_user_message,
    plan_schema,
    tool_listing,
)
from nova.ai.base import AIError, ChatMessage, ModelMissing, ProviderUnavailable
from nova.ai.manager import ModelManager
from nova.browser.controller import BrowserController
from nova.computer.base import AutomationError, Cancelled, ComputerBackend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings
from nova.security.approvals import ApprovalBroker
from nova.security.paths import FolderGuard, PathRejected
from nova.security.redact import find_secrets, redact, redact_obj
from nova.services.db import Database, utcnow
from nova.services.events import EventBus
from nova.tools.base import Risk, ToolContext, ToolRegistry, ToolResult
from nova.tools.builtin import Finish

TERMINAL = {"completed", "failed", "needs_user", "cancelled", "timeout", "error"}


@dataclass
class RunningTask:
    id: str
    instruction: str
    cancel: threading.Event = field(default_factory=threading.Event)
    task: asyncio.Task | None = None
    status: str = "queued"
    secrets: list[str] = field(default_factory=list)

    def hide(self, value):
        return redact_obj(value, self.secrets)


# Read-only tools: running one again right away gives the same result.
_READ_ONLY = INFO_TOOLS | {"list_page_parts", "list_controls", "list_windows", "list_tabs",
                          "find_by_look"}


_SEND_WORD = re.compile(r"\b(send|submit)\b", re.I)
_EXACT_TEXT = re.compile(r"\b(exactly|word for word|verbatim|what (it|the [\w ]{1,20}) says|"
                         r"all (of )?the text|read (out )?(all )?(of )?the text)\b", re.I)


def _with_exact_text(instruction: str, summary: str, text: str) -> str:
    """When the user asked for text exactly, make sure the answer has all of it.

    Seen with the real model: OCR read both lines of a picture, and the answer gave one.
    NOVA adds the text it actually read rather than trusting the model to copy it."""
    if not text.strip() or not _EXACT_TEXT.search(instruction or ""):
        return summary
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    have = (summary or "").lower()
    if all(ln.lower() in have for ln in lines):
        return summary
    shown = text.strip() if len(text) <= 1500 else text.strip()[:1500] + " ..."
    return f"{summary}\n\nThe text, exactly as NOVA read it:\n{shown}"


_RIGHT_PATH = re.compile(r"Did you mean (.+?)\?|does not exist, so NOVA listed (.+?)\. ")


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [x for v in value.values() for x in _strings(v)]
    if isinstance(value, list):
        return [x for v in value for x in _strings(v)]
    return []


def _correct_plan_paths(tracker: PlanTracker, args: dict, message: str) -> None:
    """Put a corrected path into the rest of the plan. Seen with the real model: NOVA said
    "Did you mean ...\\files\\Docs?", but the plan still showed the wrong folder and the
    model followed the plan three times."""
    m = _RIGHT_PATH.search(message or "")
    if not m:
        return
    right = Path(m.group(1) or m.group(2))
    for wrong in _strings(args):
        w = Path(wrong)
        if w.name.lower() != right.name.lower() or str(w) == str(right):
            continue
        # The wrong folder is also the start of later paths ("...\\Docs\\b.txt").
        pairs = [(str(w), str(right)), (wrong, str(right))]
        for i in range(tracker.current, len(tracker.steps)):
            text = tracker.steps[i]
            for old, new in pairs:
                if old and old in text and new not in text:
                    text = text.replace(old, new)
            tracker.steps[i] = text


def _with_sent_values(summary: str, sent: list[str]) -> str:
    """After a form was sent, the answer must match what really went (the real model once
    reported 'Topic: Support' for a form sent with 'Sales')."""
    if not sent:
        return summary
    have = (summary or "").lower()
    values = [v.split(" = ", 1)[1].strip("'") for v in sent if " = " in v]
    if all(v.lower() in have for v in values if v != "(empty)") and \
            ("(empty)" not in values or "empty" in have):
        return summary
    return f"{summary}\n\nWhat the form really sent: " + "; ".join(sent) + "."


def _tools_named_in(text: str, tools: list[str]) -> set[str]:
    """Tools a block or error message tells the model to use instead."""
    return {t for t in tools if t != "finish" and re.search(rf"\b{t}\b", text or "")}


def _window_label(w) -> str:
    """'ocr.png' (Photos): the app name helps when a title doesn't name the app."""
    from nova.computer.apps import app_name

    app = app_name(w.process)
    return f"'{w.title}'" + (f" ({app})" if app and app.lower() not in w.title.lower() else "")


class TaskStop(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class AgentEngine:
    def __init__(self, *, db: Database, bus: EventBus, approvals: ApprovalBroker,
                 models: ModelManager, registry: ToolRegistry, computer: ComputerBackend,
                 browser: BrowserController, settings: AppSettings, data_dir: Path,
                 vision=None):
        self.db, self.bus, self.approvals, self.models = db, bus, approvals, models
        self.vision = vision  # VisionService, or None when there is no vision provider
        self.registry, self.computer, self.browser = registry, computer, browser
        self.settings, self.data_dir = settings, data_dir
        self.automation = ThreadRunner("nova-automation", init_com=True)
        self.browser_runner = ThreadRunner("nova-browser")
        self.current: RunningTask | None = None
        self.stats: list[dict] = []  # per model call timings (performance testing)

    # ------------------------------------------------------------------ public API
    def start(self, instruction: str) -> RunningTask:
        if self.current and self.current.status not in TERMINAL:
            raise RuntimeError("Another task is running. Stop it first.")
        # Passwords, codes and card numbers are removed before anything stores or sees them.
        raw = instruction.strip()
        secrets = find_secrets(raw)
        rt = RunningTask(id=str(uuid.uuid4()), instruction=redact(raw, secrets), secrets=secrets)
        self.db.create_task(rt.id, rt.instruction)
        self.current = rt
        rt.task = asyncio.create_task(self._run(rt), name=f"task-{rt.id}")
        return rt

    async def stop(self, task_id: str | None = None) -> bool:
        rt = self.current
        if rt is None or rt.status in TERMINAL or (task_id and rt.id != task_id):
            return False
        rt.cancel.set()
        self.approvals.cancel_task(rt.id)
        if rt.task and not rt.task.done():
            rt.task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(rt.task), timeout=5)
            except (TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        return True

    async def shutdown(self) -> None:
        await self.stop()
        try:
            await self.browser_runner.run(self.browser.close, timeout_s=10)
        except Exception:  # noqa: BLE001
            pass
        self.automation.shutdown()
        self.browser_runner.shutdown()

    # ------------------------------------------------------------------ internals
    async def _status(self, rt: RunningTask, status: str, **extra) -> None:
        rt.status = status
        self.db.update_task(rt.id, status=status, **extra)
        await self.bus.publish("task.status", {"task_id": rt.id, "status": status,
                                               **{k: v for k, v in extra.items() if k != "finished_at"}})

    def _ctx(self, rt: RunningTask) -> ToolContext:
        return ToolContext(task_id=rt.id, computer=self.computer, automation=self.automation,
                           browser=self.browser, browser_runner=self.browser_runner,
                           settings=self.settings, folders=FolderGuard(self.db.list_folders()),
                           data_dir=self.data_dir, cancel=rt.cancel,
                           instruction=rt.instruction, vision=self.vision)

    async def _run(self, rt: RunningTask) -> None:
        summary, status, error = "", "error", None
        try:
            async with asyncio.timeout(self.settings.agent.task_timeout_s):
                status, summary = await self._loop(rt)
        except TaskStop as e:
            status, error = e.status, str(e)
        except (asyncio.CancelledError, Cancelled):
            status, error = "cancelled", "Stopped by the user."
        except TimeoutError:
            status, error = "timeout", (f"The task took longer than "
                                        f"{self.settings.agent.task_timeout_s:.0f} seconds.")
        except ModelMissing as e:
            status, error = "error", f"{e} Download it in Settings > AI model."
        except ProviderUnavailable as e:
            status, error = "error", str(e)
        except AIError as e:
            status, error = "error", str(e)
        except Exception as e:  # noqa: BLE001 - never crash the backend because of one task
            status, error = "error", f"Unexpected error: {e}"
        finally:
            await self.bus.publish("agent.control", {"active": False})
        report = rt.hide(summary or error or "")
        if status in ("cancelled", "timeout", "error"):
            for step_id in self.db.close_running_steps(rt.id, "cancelled" if status == "cancelled"
                                                       else "failed"):
                await self.bus.publish("step.finished", {"task_id": rt.id, "step_id": step_id,
                                                         "status": "cancelled" if status == "cancelled"
                                                         else "failed"})
        self.db.update_task(rt.id, status=status, summary=report, error=rt.hide(error), finished_at=utcnow())
        rt.status = status
        self.db.audit("task.finished", {"status": status, "summary": report[:500]}, rt.id)
        await self.bus.publish("task.finished", {"task_id": rt.id, "status": status,
                                                 "summary": report, "error": error})

    async def _chat(self, messages: list[ChatMessage], schema: dict, *, plan: bool) -> dict:
        ms = self.settings.model
        t0 = time.monotonic()
        kwargs = dict(temperature=ms.temperature_plan if plan else ms.temperature_step,
                      num_ctx=ms.num_ctx, think=ms.think_for_planning and plan,
                      keep_alive=self.models.keep_alive, num_thread=ms.num_thread,
                      num_predict=ms.max_reply_tokens)
        try:
            res = await self.models.provider.chat_json(ms.reasoning_model, messages, schema,
                                                       **kwargs)
        except AIError as e:
            if "too long" not in str(e):
                raise
            # One retry after a stalled reply (seen on a real PC under memory pressure).
            await self.bus.publish("agent.model_retry", {"error": str(e)})
            res = await self.models.provider.chat_json(ms.reasoning_model, messages, schema,
                                                       **kwargs)
        self.stats.append({"kind": "plan" if plan else "step", "wall_s": time.monotonic() - t0,
                           "prompt_tokens": res.prompt_tokens, "output_tokens": res.output_tokens,
                           "load_s": res.load_seconds})
        try:
            data = json.loads(res.content)
        except json.JSONDecodeError as e:
            raise ValueError(f"Reply was not valid JSON: {e}") from e
        if not isinstance(data, dict):
            raise ValueError("Reply must be a JSON object.")
        return data

    async def _plan(self, rt: RunningTask, tools: list[str]) -> dict:
        folders = self.db.list_folders()
        sys = PLANNER_SYSTEM.format(tools=tool_listing(self.registry.prompt_listing(tools), tools),
                                    folders=", ".join(folders) or "(none)")
        messages = [ChatMessage(role="system", content=sys),
                    ChatMessage(role="user", content=rt.instruction)]
        last_err = ""
        for _ in range(self.settings.agent.max_invalid_model_replies):
            try:
                data = await self._chat(messages, plan_schema(tools), plan=True)
                steps, step_tools = [], []
                for item in data.get("steps", []):
                    if isinstance(item, dict):
                        text, name = str(item.get("do", "")).strip(), str(item.get("tool", ""))
                    else:
                        text, name = str(item).strip(), ""
                    if text:
                        steps.append(text)
                        step_tools.append(name if name in tools else "")
                return {"goal": str(data.get("goal", rt.instruction)), "steps": steps[:12],
                        "tools": step_tools[:12],
                        "clarification": str(data.get("clarification", "") or "").strip()}
            except ValueError as e:
                last_err = str(e)
                messages.append(ChatMessage(role="user", content=f"Invalid reply: {e}. Reply only "
                                                                 "with the JSON object."))
        raise TaskStop("error", f"The AI model could not produce a valid plan ({last_err}).")

    async def _observe(self, ctx: ToolContext, kinds: set[str]) -> str:
        if "desktop" not in kinds and "web" not in kinds:
            # File tasks do not need the screen; showing it made the model go to the window
            # in front (Chrome) instead of using the file tools.
            return "(The screen is not needed for this task. Use the tools listed.)"
        budget = self.settings.agent.observation_char_budget
        lines: list[str] = []
        try:
            fg = await ctx.auto(self.computer.apps.foreground, timeout_s=10)
            wins = await ctx.auto(self.computer.apps.list_windows, timeout_s=10)
            lines.append(f"Window in front: {_window_label(fg)}" if fg else "Window in front: (none)")
            others = [_window_label(w) for w in wins if not fg or w.handle != fg.handle][:10]
            lines.append("Other open windows: " + ("; ".join(others) or "(none)"))
            if fg:
                try:
                    txt = await ctx.auto(self.computer.reader.window_text, fg.handle,
                                         budget // 2, timeout_s=10)
                    if txt:
                        lines.append(f"Text in front window:\n{txt}")
                except AutomationError:
                    lines.append("Text in front window: (could not read)")
        except AutomationError as e:
            lines.append(f"Could not observe the screen: {e}")
        return "\n".join(lines)[:budget]

    async def _screenshot(self, ctx: ToolContext) -> str | None:
        s = self.settings.screen
        if s.keep_screenshots == 0:
            return None
        try:
            shot = await ctx.auto(self.computer.screen.capture, s.screenshot_max_width,
                                  s.screenshot_jpeg_quality, timeout_s=10)
        except Exception:  # noqa: BLE001 - screenshots are best effort
            return None
        folder = self.data_dir / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{ctx.task_id}-{uuid.uuid4().hex[:8]}.jpg"
        path.write_bytes(shot.jpeg)
        self._prune_screenshots(folder, s.keep_screenshots)
        return str(path)

    @staticmethod
    def _prune_screenshots(folder: Path, keep: int) -> None:
        files = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
        for p in files[:-keep] if len(files) > keep else []:
            try:
                p.unlink()
            except OSError:
                pass

    def _recent_history(self, history: list[str]) -> list[str]:
        """Recent steps for the prompt: the latest result in full (a page's parts list can
        be long, and a 600-character cut once hid a form's Send button), older ones short."""
        recent = history[-self.settings.agent.history_steps_in_prompt:]
        if not recent:
            return recent
        full = max(self.settings.agent.observation_char_budget,
                   self.settings.browser.snapshot_char_budget) + 600
        return [h if len(h) <= 400 else h[:400] + " ..." for h in recent[:-1]] + [recent[-1][:full]]

    async def _next_action(self, rt, tracker: PlanTracker, history, observation, note,
                           tools: list[str], info: list[str]):
        folders = self.db.list_folders()
        sys = ACTOR_SYSTEM.format(tools=tool_listing(self.registry.prompt_listing(tools), tools))
        user = actor_user_message(rt.instruction, tracker.render(), tracker.next_step_text(),
                                  rt.hide(self._recent_history(history)), rt.hide(info),
                                  observation, folders, note)
        messages = [ChatMessage(role="system", content=sys), ChatMessage(role="user", content=user)]
        schema = self.registry.action_schema(tools)
        last_err = ""
        for _ in range(self.settings.agent.max_invalid_model_replies):
            try:
                data = await self._chat(messages, schema, plan=False)
                action = data.get("action") or {}
                if not isinstance(action, dict):
                    raise ValueError("'action' must be an object with 'tool' and 'args'.")
                tool, args = self.registry.parse(str(action.get("tool", "")), action.get("args"))
                return tool, args, str(data.get("thought", ""))[:500], str(data.get("expect", ""))[:300]
            except ValueError as e:
                last_err = str(e)
                await self.bus.publish("agent.invalid_reply", {"task_id": rt.id, "error": last_err})
                self.db.audit("model.invalid_reply", {"error": last_err}, rt.id)
                messages.append(ChatMessage(role="assistant", content="(invalid)"))
                messages.append(ChatMessage(role="user", content=f"That reply was invalid: {e}. "
                                                                 "Reply with one valid JSON action."))
        raise TaskStop("error", f"The AI model kept giving invalid actions ({last_err}).")

    def _missing_requirements(self, rt: RunningTask, ctx: ToolContext, successful: int) -> str:
        """What the user's request still needs before 'done' may be accepted ('' if nothing)."""
        from nova.tools.builtin import required_launches, url_in_text

        if successful == 0:
            return ("No action has been done yet in this task. Do the task with a tool first, "
                    "or finish with need_user and explain why.")
        todo = required_launches(rt.instruction, self.settings.allowed_apps) - ctx.launched_apps
        if todo:
            app = sorted(todo)[0]
            return (f"The user asked to open {app}, but launch_app has not succeeded for it. "
                    f"Call launch_app with app '{app}' (even if it already seems open).")
        if url_in_text(rt.instruction) and not ctx.web_page_opened:
            return "The user named a website. Call open_web_page with that address first."
        if is_form_task(rt.instruction) and _SEND_WORD.search(rt.instruction) and not ctx.form_sent:
            # Seen with the real model: "successfully submitted" without any send.
            return ("The form has not been sent yet. Fill in what the user gave, then click "
                    "the form's send button with click_web.")
        return ""

    async def _loop(self, rt: RunningTask) -> tuple[str, str]:
        ag = self.settings.agent
        await self._status(rt, "planning")
        await self.models.ensure_ready()
        await self.models.prepare_exclusive(self.settings.model.reasoning_model)
        kinds = task_kinds(rt.instruction)
        focus = tools_for(kinds, self.registry.names(),
                          vision=bool(self.vision is not None and self.vision.enabled))
        plan = await self._plan(rt, focus)
        if plan["steps"]:
            from nova.tools.builtin import APPS, _asked_to_save, required_launches

            plan["steps"], plan["tools"] = repair_plan(
                plan["steps"], plan["tools"],
                launches={k: APPS[k].display for k in
                          required_launches(rt.instruction, self.settings.allowed_apps)},
                asked_to_save=_asked_to_save(rt.instruction), instruction=rt.instruction)
        self.db.update_task(rt.id, plan=plan)
        await self.bus.publish("task.plan", {"task_id": rt.id, **plan})
        if not plan["steps"] and plan["clarification"]:
            return "needs_user", plan["clarification"]

        await self._status(rt, "running")
        ctx = self._ctx(rt)
        history: list[str] = []
        failures = 0
        last_signature, repeats = None, 0
        last_ok = False           # the previous action ran and succeeded
        successful_actions, early_finishes = 0, 0
        note = None
        tracker = PlanTracker(plan["steps"], plan.get("tools", []))
        form_task = is_form_task(rt.instruction)
        info: list[str] = []      # latest useful results, kept in full for the answer
        stuck = False             # last action was blocked, denied or a pointless repeat
        stuck_tool, stuck_reason = "", ""
        last_read_text = ""       # text the last read tool returned, for exact answers
        last_sent: list[str] = []  # "Label = 'value'" for the last form NOVA sent
        for index in range(1, ag.max_actions + 1):
            if rt.cancel.is_set():
                raise Cancelled()
            observation = await self._observe(ctx, kinds)
            menu = focus
            if stuck:
                # Help a stuck model: the planned step's tool (or the next one), tools the
                # last message pointed to, or finish; never the tool that just got nowhere
                # (the real model repeated a blocked action until the task stopped).
                narrowed = set(tracker.upcoming_tools()) | _tools_named_in(stuck_reason, focus)
                if "desktop" in kinds and not tracker.finished:
                    narrowed.add("launch_app")
                if "Did you mean" not in stuck_reason and stuck_tool != "find_by_look":
                    # Keep the tool when the message offers a corrected call (a path hint), or
                    # for find_by_look, which may be tried with other words.
                    narrowed.discard(stuck_tool)
                menu = [t for t in focus if t in narrowed or t == "finish"]
                note = (note + " " if note else "") + (
                    "Your last action did not help. " + tracker.next_step_text())
            tool, args, thought, expect = await self._next_action(rt, tracker, history,
                                                                  observation, note, menu, info)
            note = None
            stuck, stuck_tool, stuck_reason = False, "", ""
            if isinstance(tool, Finish):
                missing = self._missing_requirements(rt, ctx, successful_actions)
                if args.status == "done" and missing:
                    # Never report "done" for work that was not carried out (seen on a real PC:
                    # "Launch Chrome" finished after only looking at the open windows).
                    early_finishes += 1
                    if early_finishes >= 3:
                        return "needs_user", ("NOVA could not confirm the task was done: "
                                              f"{missing} " + args.summary)
                    history.append(f"#{index} finish -> REJECTED: {missing}")
                    note = missing
                    continue
                status = {"done": "completed", "failed": "failed", "need_user": "needs_user"}[args.status]
                summary = args.summary
                if args.status == "done":
                    summary = _with_exact_text(rt.instruction, summary, last_read_text)
                    summary = _with_sent_values(summary, last_sent)
                return status, summary

            signature = (tool.name, args.model_dump_json())
            repeats = repeats + 1 if signature == last_signature else 0
            last_signature = signature
            # Reading the same thing again right away gives the same answer, so the second
            # time is already blocked for read-only tools; others are blocked the third time.
            # Only a repeat of something that worked: a repeat of a blocked action gets the
            # tool's own reason again, with its path hint (it had got "this was just done").
            repeat_block = last_ok and repeats >= (1 if tool.name in _READ_ONLY else 2)
            last_ok = False

            try:
                assessment = await tool.assess(args, ctx)
            except PathRejected as e:
                from nova.tools.base import Assessment
                assessment = Assessment(risk=Risk.DENY, description=tool.describe(args),
                                        deny_reason=str(e))
            self.db.audit("tool.proposed", rt.hide({"tool": tool.name, "args": args.model_dump(),
                                                    "risk": assessment.risk.value,
                                                    "description": assessment.description}), rt.id)
            if repeat_block:
                from nova.tools.base import Assessment
                assessment = Assessment(
                    risk=Risk.DENY, description=assessment.description,
                    deny_reason=("This was just done and its result is above. Use that result: "
                                 "do the next step or finish." if tool.name in _READ_ONLY else
                                 "This exact action was already done twice. Use the earlier "
                                 "result, choose a different action, or finish."))
            step_id = self.db.add_step(rt.id, index, tool.name, rt.hide(args.model_dump()),
                                       rt.hide(thought))
            step_evt = {"task_id": rt.id, "step_id": step_id, "index": index, "tool": tool.name,
                        "args": rt.hide(args.model_dump()),
                        "description": rt.hide(assessment.description),
                        "thought": rt.hide(thought), "expect": rt.hide(expect)}

            if assessment.risk == Risk.DENY:
                msg = rt.hide(f"Blocked: {assessment.deny_reason}")
                self.db.finish_step(step_id, "blocked", msg)
                await self.bus.publish("step.finished", {**step_evt, "status": "blocked", "result": msg})
                history.append(f"#{index} {tool.name} {args.model_dump_json()} -> BLOCKED: "
                               f"{assessment.deny_reason}")
                failures += 1
                stuck, stuck_tool, stuck_reason = True, tool.name, assessment.deny_reason or ""
                _correct_plan_paths(tracker, args.model_dump(), stuck_reason)
                if repeat_block and tool.name in _READ_ONLY:
                    # The result is already there, so this planned step is done.
                    tracker.record_success(tool.name)
                if failures >= ag.max_consecutive_failures:
                    raise TaskStop("failed", f"Stopped after {failures} failed or blocked actions. "
                                             f"Last: {msg}")
                continue

            if assessment.risk == Risk.CONFIRM:
                self.db.finish_step(step_id, "awaiting_approval", None)
                await self.bus.publish("step.started", {**step_evt, "status": "awaiting_approval"})
                await self._status(rt, "awaiting_approval")
                decision = await self.approvals.request(rt.id, tool.name, rt.hide(args.model_dump()),
                                                        rt.hide(assessment.description),
                                                        rt.hide(thought),
                                                        timeout_s=ag.approval_timeout_s)
                self.db.audit("approval." + decision, rt.hide({"tool": tool.name,
                                                               "description": assessment.description}),
                              rt.id)
                if decision == "cancelled" or rt.cancel.is_set():
                    raise Cancelled()
                await self._status(rt, "running")
                if decision != "approved":
                    msg = "The user did not approve this action." if decision == "denied" else \
                        "No answer from the user in time."
                    self.db.finish_step(step_id, "denied", msg)
                    await self.bus.publish("step.finished", {**step_evt, "status": "denied", "result": msg})
                    history.append(f"#{index} {tool.name} {args.model_dump_json()} -> DENIED BY USER")
                    note = "The user denied the last action. Do not try it again. Finish if needed."
                    continue

            await self.bus.publish("step.started", {**step_evt, "status": "running"})
            await self.bus.publish("agent.control", {"active": True, "description": assessment.description})
            try:
                result = await tool.run(args, ctx)
            except Cancelled:
                raise
            except (AutomationError, PathRejected) as e:
                result = ToolResult(ok=False, message=str(e))
            except Exception as e:  # noqa: BLE001
                result = ToolResult(ok=False, message=f"Unexpected error in {tool.name}: {e}")
            finally:
                await self.bus.publish("agent.control", {"active": False})
            if rt.cancel.is_set():
                raise Cancelled()

            shot = result.data.get("screenshot") or await self._screenshot(ctx)
            status = "done" if result.ok else "failed"
            self.db.finish_step(step_id, status, rt.hide(result.message), shot)
            self.db.audit("tool.result", {"tool": tool.name, "ok": result.ok,
                                          "verified": result.verified,
                                          "message": rt.hide(result.message[:500])}, rt.id)
            await self.bus.publish("step.finished", {**step_evt, "status": status,
                                                     "result": rt.hide(result.message),
                                                     "verified": result.verified,
                                                     "screenshot": shot})
            check = "" if result.verified is None else (" (verified)" if result.verified else
                                                         " (NOT verified)")
            history.append(f"#{index} {tool.name} {args.model_dump_json()} -> "
                           f"{'OK' if result.ok else 'FAILED'}{check}: {result.message}")
            failures = 0 if result.ok else failures + 1
            last_ok = result.ok
            _correct_plan_paths(tracker, args.model_dump(), result.message)
            if result.ok:
                successful_actions += 1
                if result.data.get("form_complete"):
                    tracker.skip_repeatable()
                if tool.name == "click_web" and form_task and not result.data.get("sent"):
                    pass  # only really sending the form completes the send step
                elif result.verified is not False:
                    tracker.record_success(tool.name)
                if result.data.get("sent") is not None:
                    ctx.form_sent = True
                if tool.name in INFO_TOOLS:
                    info = (info + [f"From {tool.name}:\n{result.message}"])[-2:]
                if isinstance(result.data.get("text"), str):
                    last_read_text = result.data["text"]
                if isinstance(result.data.get("sent"), list):
                    last_sent = result.data["sent"]
            else:
                stuck, stuck_tool, stuck_reason = True, tool.name, result.message
            if failures >= ag.max_consecutive_failures:
                raise TaskStop("failed", f"Stopped after {failures} failed actions in a row. "
                                         f"Last error: {result.message}")
        raise TaskStop("failed", f"Reached the limit of {ag.max_actions} actions without finishing.")
