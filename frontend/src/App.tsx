import { useState } from "react"
import { Check, Copy, Loader2, X } from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Toaster } from "@/components/ui/sonner"
import {
  api,
  errorMessage,
  shortHost,
  shortLink,
  type ShortURL,
} from "@/lib/api"

function CopyButton({ value }: { value: string }) {
  const [copied, setCopied] = useState(false)

  const copy = async () => {
    await navigator.clipboard.writeText(value)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <Button variant="ghost" size="icon" onClick={copy} aria-label="Copy link">
      {copied ? (
        <Check className="size-4 text-emerald-500" />
      ) : (
        <Copy className="size-4" />
      )}
    </Button>
  )
}

export default function App() {
  const [url, setUrl] = useState("")
  const [title, setTitle] = useState("")
  const [showTitle, setShowTitle] = useState(false)
  const [creating, setCreating] = useState(false)
  const [created, setCreated] = useState<ShortURL | null>(null)

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!url.trim()) return
    setCreating(true)
    try {
      setCreated(
        await api.createUrl({
          original_url: url.trim(),
          ...(showTitle && title.trim() ? { title: title.trim() } : {}),
        }),
      )
      setUrl("")
      setTitle("")
    } catch (err) {
      toast.error("Could not create short URL", {
        description: errorMessage(err),
      })
    } finally {
      setCreating(false)
    }
  }

  return (
    <div className="grid min-h-svh place-items-center p-6">
      <div className="flex w-full max-w-xl flex-col items-center gap-12">
        <h1 className="text-7xl font-semibold tracking-tight">smol</h1>

        <div className="flex w-full flex-col items-center gap-3">
          <form onSubmit={submit} className="flex w-full gap-3">
            <Input
              aria-label="Destination URL"
              placeholder="Paste a long URL"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              autoFocus
              className="h-14 text-lg"
            />
            <Button type="submit" disabled={creating} className="h-14 px-8 text-lg">
              {creating && <Loader2 className="size-5 animate-spin" />}
              Shorten
            </Button>
          </form>

          {showTitle ? (
            <div className="flex w-full animate-in fade-in slide-in-from-bottom-1 items-center gap-2 duration-200">
              <Input
                aria-label="Title"
                placeholder="Title (optional)"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="h-11"
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="Remove title field"
                onClick={() => {
                  setShowTitle(false)
                  setTitle("")
                }}
              >
                <X className="size-4" />
              </Button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setShowTitle(true)}
              className="text-muted-foreground hover:text-foreground text-sm transition-colors"
            >
              + Add title
            </button>
          )}
        </div>

        {created && (
          <div
            key={created.short_code}
            className="flex animate-in fade-in slide-in-from-bottom-2 zoom-in-95 items-center gap-1 rounded-md border px-4 py-2 duration-300"
          >
            <a
              href={shortLink(created.short_code)}
              target="_blank"
              rel="noreferrer"
              className="hover:underline"
            >
              <span className="text-muted-foreground">{shortHost()}/</span>
              <span className="font-medium text-violet-500 dark:text-violet-400">
                {created.short_code}
              </span>
            </a>
            <CopyButton value={shortLink(created.short_code)} />
          </div>
        )}
      </div>

      <Toaster position="bottom-right" />
    </div>
  )
}
