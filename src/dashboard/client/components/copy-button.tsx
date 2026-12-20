import { useEffect, useState } from 'react'
import { Check, Copy, CircleAlert } from 'lucide-react'
import { Button } from './ui/button'

export function CopyButton({ value, label, showLabel }: { value: string; label: string; showLabel?: boolean }) {
  const [feedback, setFeedback] = useState('')
  useEffect(() => {
    if (!feedback) return
    const timer = setTimeout(() => setFeedback(''), 1500)
    return () => clearTimeout(timer)
  }, [feedback])

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setFeedback('Copied')
    } catch {
      setFeedback('Copy failed')
    }
  }
  return (
    <Button className="copy-button text-muted-foreground" variant={showLabel ? 'outline' : 'ghost'}
      size={showLabel ? 'sm' : 'icon-sm'} onClick={copy} title={feedback || label} aria-label={feedback || label}>
      {!feedback ? <Copy /> : feedback === 'Copied' ? <Check className="text-success" /> : <CircleAlert className="text-destructive" />}
      {showLabel && (feedback || label)}
    </Button>
  )
}
