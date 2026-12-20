import { useEffect, useRef, useState } from 'react'
import { Terminal } from 'lucide-react'
import { Button } from './ui/button'

export function Logs({ pod, onClose }: { pod: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const output = useRef<HTMLPreElement>(null)
  const [text, setText] = useState('')

  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    const controller = new AbortController()
    const hide = () => { if (document.hidden) modal.close() }
    document.addEventListener('visibilitychange', hide)

    async function read() {
      const response = await fetch('/api/logs/' + encodeURIComponent(pod), { signal: controller.signal })
      if (!response.ok || !response.body) throw new Error('Logs unavailable')
      for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
        setText(previous => (previous + chunk).slice(-64_000))
      }
    }
    read().catch(() => {
      if (!controller.signal.aborted) setText('Logs unavailable')
    })
    return () => {
      document.removeEventListener('visibilitychange', hide)
      controller.abort()
    }
  }, [pod])

  useEffect(() => {
    if (output.current) output.current.scrollTop = output.current.scrollHeight
  }, [text])

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="pod-name"
      className="m-auto w-4xl max-w-[95vw] rounded-xl border bg-card text-foreground shadow-lg backdrop:bg-black/50">
      <div className="flex items-center gap-3 p-4">
        <Terminal className="size-5 shrink-0" />
        <h2 id="pod-name" className="mr-auto truncate font-mono text-sm">{pod}</h2>
        <Button variant="outline" size="sm" onClick={() => dialog.current?.close()}>Close</Button>
      </div>
      <pre ref={output} id="log-output" className="h-[60vh] overflow-auto bg-slate-950 p-4 text-xs leading-5 whitespace-pre-wrap text-slate-100 [overflow-wrap:anywhere]">
        {text || 'Waiting for logs…'}
      </pre>
    </dialog>
  )
}
