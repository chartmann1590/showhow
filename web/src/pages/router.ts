import { useCallback, useEffect } from 'react'
import { useNavigate as useNav } from 'react-router'

export const useNavigate = () => {
  const nav = useNav()
  return useCallback((to: string, replace = false) => { nav(to, { replace }) }, [nav])
}

/** Keeps in-app links from abandoning a recording that is still running. */
export function useBlocker(active: boolean) {
  useEffect(() => {
    if (!active) return
    const stop = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest?.('a')
      if (a && a.origin === location.origin && !a.target) { e.preventDefault(); e.stopPropagation() }
    }
    document.addEventListener('click', stop, true)
    return () => document.removeEventListener('click', stop, true)
  }, [active])
}
