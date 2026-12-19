import { getLanguage, translate } from './i18n'
import type { Language } from './i18n'

function makeFormats(language: Language) {
  return {
    money: new Intl.NumberFormat(language, { style: 'currency', currency: 'CNY' }),
    decimal: new Intl.NumberFormat(language, { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
    percent: new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 2 }),
    integer: new Intl.NumberFormat(language),
    time: new Intl.DateTimeFormat(language, { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short', hourCycle: 'h23' }),
  }
}
const formats = { 'zh-CN': makeFormats('zh-CN'), 'zh-TW': makeFormats('zh-TW'), en: makeFormats('en') }
export const formatMoney = (value: string | number) => formats[getLanguage()].money.format(Number(value))
export const formatDecimal = (value: string | number) => formats[getLanguage()].decimal.format(Number(value))
export const formatPercent = (value: string | number) => formats[getLanguage()].percent.format(Number(value))
export const formatInteger = (value: number) => formats[getLanguage()].integer.format(value)
export const formatTime = (value: string) => formats[getLanguage()].time.format(new Date(value))

export function errorMessage(error: Error) {
  return translate(error instanceof TypeError ? '暂时无法连接服务，请检查连接后重试。' : error.message)
}

export function profitTone(value: number) {
  if (value > 0) return 'metric-positive'
  if (value < 0) return 'metric-negative'
}

export function signPrefix(value: number) {
  if (value > 0) return '+'
  if (value < 0) return '−'
  return ''
}
