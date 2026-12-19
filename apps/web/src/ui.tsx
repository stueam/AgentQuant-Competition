import { useLanguage } from './i18n'
import { CircleAlert } from 'lucide-react'
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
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
  return <p className="loading" role="status"><span className="spinner" aria-hidden="true" />{typeof children === 'string' ? t(children) : children}</p>
}

// Make the labelled region keyboard-scrollable when its table extends beyond the viewport.
export function ScrollTable({ label, children }: Readonly<{ label: string; children: ReactNode }>) {
  const region = useRef<HTMLElement>(null)
  const [scrollable, setScrollable] = useState(false)
  useLayoutEffect(() => {
    const element = region.current!
    const measure = () => setScrollable(element.scrollWidth > element.clientWidth || element.scrollHeight > element.clientHeight)
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    if (element.firstElementChild) observer.observe(element.firstElementChild)
    measure()
    return () => observer.disconnect()
  }, [])
  return <section className="table-scroll" ref={region} aria-label={label} tabIndex={scrollable ? 0 : undefined}>
    {children}
  </section>
}
