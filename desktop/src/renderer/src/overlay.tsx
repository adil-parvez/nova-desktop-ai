import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'

function Overlay() {
  const [text, setText] = useState('NOVA is working')
  useEffect(() => {
    const off = window.nova.onOverlayText(setText)
    void window.nova.overlayText().then(setText)
    return off
  }, [])
  return (
    <div className="m-1 flex items-center gap-3 rounded-xl bg-red-600/95 px-4 py-2 text-sm text-white shadow-lg">
      <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-white" />
      <span className="flex-1 truncate">NOVA is controlling your computer: {text}</span>
      <span className="shrink-0 font-medium">Ctrl+Alt+Esc to stop</span>
    </div>
  )
}

document.body.style.background = 'transparent'
createRoot(document.getElementById('root')!).render(<Overlay />)
