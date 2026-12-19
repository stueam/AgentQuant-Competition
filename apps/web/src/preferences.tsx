import { Check, Languages, Monitor, Moon, Sun } from 'lucide-react'
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { languages, setLanguage, useLanguage } from './i18n'
import type { Language } from './i18n'
import { readLocal, writeLocal } from './storage'

const languageChoices = (Object.keys(languages) as Language[]).map(code => ({ value: code, label: languages[code], lang: code }))
const themes = { system: '跟随系统', light: '浅色', dark: '深色' } as const
type Theme = keyof typeof themes

export function Preferences() {
  const { language, t } = useLanguage()
  const [theme, setTheme] = useState<Theme>(() => {
    const saved = readLocal('theme')
    return saved === 'system' || saved === 'light' ? saved : 'dark'
  })
  useLayoutEffect(() => {
    const system = matchMedia('(prefers-color-scheme: dark)')
    const apply = () => {
      const preferred = system.matches ? 'dark' : 'light'
      const effective = theme === 'system' ? preferred : theme
      document.documentElement.dataset.theme = effective
      document.querySelector('meta[name="theme-color"]')?.setAttribute('content', effective === 'light' ? '#ffffff' : '#09090b')
    }
    apply()
    if (theme !== 'system') return
    system.addEventListener('change', apply)
    return () => system.removeEventListener('change', apply)
  }, [theme])
  const ThemeIcon = { system: Monitor, light: Sun, dark: Moon }[theme]
  return <>
    <PreferenceMenu label={t('外观')} icon={<ThemeIcon size={18} aria-hidden="true" />} value={theme}
      choices={(Object.keys(themes) as Theme[]).map(value => ({ value, label: t(themes[value]) }))}
      onChange={value => { setTheme(value); writeLocal('theme', value) }} />
    <PreferenceMenu label={t('切换语言')} icon={<Languages size={18} aria-hidden="true" />} value={language}
      choices={languageChoices} onChange={setLanguage} />
  </>
}

function PreferenceMenu<T extends string>({ choices, icon, label, value, onChange }: Readonly<{
  choices: { value: T; label: string; lang?: string }[]
  icon: ReactNode
  label: string
  value: T
  onChange: (choice: T) => void
}>) {
  const [open, setOpen] = useState(false)
  const menuId = useId()
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const options = useRef<(HTMLButtonElement | null)[]>([])
  const selected = choices.findIndex(choice => choice.value === value)
  useLayoutEffect(() => {
    if (open) options.current[selected]?.focus()
  }, [open, selected])
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  function close() {
    setOpen(false)
    trigger.current?.focus()
  }
  return (
    <div className="pref-control" ref={root} onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false) }}>
      <button className="pref-button" ref={trigger} type="button" aria-label={label} aria-haspopup="menu"
        aria-controls={open ? menuId : undefined} aria-expanded={open} onClick={() => setOpen(!open)}
        onKeyDown={e => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); setOpen(true) } }}>
        {icon}
      </button>
      {!open && <span className="pref-tip" role="tooltip">{label}</span>}
      {open && <div className="preference-menu" id={menuId} role="menu" tabIndex={-1} aria-label={label}
        onKeyDown={e => {
          const index = options.current.indexOf(document.activeElement as HTMLButtonElement)
          const count = choices.length
          if (e.key === 'Escape') { e.preventDefault(); close(); return }
          const next = { ArrowDown: (index + 1) % count, ArrowUp: (index + count - 1) % count, Home: 0, End: count - 1 }[e.key]
          if (next !== undefined) { e.preventDefault(); options.current[next]?.focus() }
        }}>
        {choices.map((choice, i) => <button type="button" key={choice.value} role="menuitemradio" aria-checked={i === selected}
          tabIndex={-1} lang={choice.lang} ref={node => { options.current[i] = node }}
          onClick={() => { onChange(choice.value); close() }}>{choice.label}{i === selected && <Check size={15} aria-hidden="true" />}</button>)}
      </div>}
    </div>
  )
}
