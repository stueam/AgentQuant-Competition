import { useLanguage } from './i18n'
import { CircleAlert } from 'lucide-react'
import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { errorMessage } from './format'

export function Feedback({ error, retry }: Readonly<{ error: Error; retry?: () => void }>) {
  const { t } = useLanguage()
  return (
    <div className="feedback" role="alert">
      <CircleAlert size={17} aria-hidden="true" />
      <span>{errorMessage(error)}</span>
      {retry && <button type="button" className="button secondary" onClick={retry}>{t("重试")}</button>}
    </div>
  )
}

export function Loading({ children }: Readonly<{ children: ReactNode }>) {
  const { t } = useLanguage()
  return <output className="loading"><span className="spinner" aria-hidden="true" />{typeof children === 'string' ? t(children) : children}</output>
}

// Make the labelled region keyboard-scrollable when its table extends beyond the viewport.
export function ScrollTable({ label, children }: Readonly<{ label: string; children: ReactNode }>) {
  const region = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const element = region.current
    if (!element) return
    // A scroll container may not be reachable by Tab when the table contains buttons.
    const syncKeyboardAccess = () => {
      if (element.scrollWidth > element.clientWidth || element.scrollHeight > element.clientHeight) {
        element.tabIndex = 0
      } else {
        element.removeAttribute('tabindex')
      }
    }
    const observer = new ResizeObserver(syncKeyboardAccess)
    observer.observe(element)
    if (element.firstElementChild) observer.observe(element.firstElementChild)
    syncKeyboardAccess()
    return () => observer.disconnect()
  }, [])
  return <section className="table-scroll" ref={region} aria-label={label}>
    {children}
  </section>
}
