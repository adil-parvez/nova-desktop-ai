// Talks to the local NOVA backend. The URL and token come from Electron's main process.
import type { NovaEvent } from './types'

export class NovaApi {
  constructor(public url: string, private token: string) {}

  async req<T = any>(path: string, init: RequestInit = {}): Promise<T> {
    const res = await fetch(this.url + path, {
      ...init,
      headers: { 'X-Nova-Token': this.token, 'Content-Type': 'application/json', ...(init.headers ?? {}) }
    })
    if (!res.ok) {
      let detail = res.statusText
      try {
        const body = await res.json()
        detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
      } catch { /* not JSON */ }
      throw new Error(detail || `Request failed (${res.status})`)
    }
    return res.json() as Promise<T>
  }

  get = <T = any>(p: string) => this.req<T>(p)
  post = <T = any>(p: string, body?: unknown) => this.req<T>(p, { method: 'POST', body: JSON.stringify(body ?? {}) })
  put = <T = any>(p: string, body: unknown) => this.req<T>(p, { method: 'PUT', body: JSON.stringify(body) })
  del = <T = any>(p: string) => this.req<T>(p, { method: 'DELETE' })

  screenshotUrl(name: string): Promise<string> {
    // Fetch with the token header and hand the UI a blob URL.
    return fetch(`${this.url}/api/screenshots/${encodeURIComponent(name)}`, { headers: { 'X-Nova-Token': this.token } })
      .then((r) => r.blob())
      .then((b) => URL.createObjectURL(b))
  }

  /** Live events with automatic reconnect. Returns a function that closes the stream. */
  events(onEvent: (e: NovaEvent) => void, onOpenChange?: (open: boolean) => void): () => void {
    let ws: WebSocket | null = null
    let closed = false
    let retry = 500
    const connect = () => {
      ws = new WebSocket(`${this.url.replace('http', 'ws')}/api/events?token=${encodeURIComponent(this.token)}`)
      ws.onopen = () => { retry = 500; onOpenChange?.(true) }
      ws.onmessage = (m) => { try { onEvent(JSON.parse(m.data)) } catch { /* ignore */ } }
      ws.onclose = () => {
        onOpenChange?.(false)
        if (!closed) setTimeout(connect, (retry = Math.min(retry * 2, 8000)))
      }
    }
    connect()
    return () => { closed = true; ws?.close() }
  }
}
