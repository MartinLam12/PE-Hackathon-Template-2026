export interface ShortURL {
  id: number
  user_id: number | null
  short_code: string
  original_url: string
  title: string | null
  is_active: boolean
  created_at: string | null
  updated_at: string | null
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.message ?? `Request failed (${res.status})`)
  }
  return res.json()
}

export const api = {
  createUrl: (data: { original_url: string; title?: string }) =>
    request<ShortURL>("/urls", { method: "POST", body: JSON.stringify(data) }),
}

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

export function shortLink(code: string): string {
  const base =
    import.meta.env.VITE_SHORT_LINK_BASE ?? window.location.origin
  return `${base}/${code}`
}

export function shortHost(): string {
  return new URL(import.meta.env.VITE_SHORT_LINK_BASE ?? window.location.origin)
    .host
}
