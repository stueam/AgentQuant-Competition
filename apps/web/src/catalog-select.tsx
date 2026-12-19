import * as Select from '@radix-ui/react-select'
import { Check, ChevronDown, Database } from 'lucide-react'
import type { Catalog } from './api'
import { useLanguage } from './i18n'

type Props = {
  id: string
  label: string
  entries?: Catalog['datasets']
  value: string
  placeholder: string
  disabled?: boolean
  showId?: boolean
  onChange: (value: string) => void
}

export function CatalogSelect({ id, label, entries, value, placeholder, disabled, showId, onChange }: Readonly<Props>) {
  const { t } = useLanguage()
  return <Select.Root value={value} onValueChange={onChange} disabled={!entries?.length || disabled}>
    <Select.Trigger id={id} aria-label={label} className={'catalog-trigger' + (showId ? ' dataset-trigger' : '')}>
      {showId && <Database size={18} aria-hidden="true" />}
      <span className="catalog-caption"><Select.Value placeholder={placeholder} />{showId && value && <code>{value}</code>}</span>
      <Select.Icon><ChevronDown size={16} /></Select.Icon>
    </Select.Trigger>
    <Select.Portal>
      <Select.Content position="popper" sideOffset={6} collisionPadding={12} className={'catalog-popup' + (showId ? ' dataset-menu' : '')}>
        <Select.Viewport>{entries?.map(item => <Select.Item key={item.id} value={item.id} textValue={t(item.name)} className="catalog-option">
          <span><Select.ItemText>{t(item.name)}</Select.ItemText>{showId && <code>{item.id}</code>}</span>
          <Select.ItemIndicator><Check size={16} /></Select.ItemIndicator>
        </Select.Item>)}</Select.Viewport>
      </Select.Content>
    </Select.Portal>
  </Select.Root>
}
