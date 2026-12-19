import { useLanguage } from '../i18n'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { graphic, init, use as registerCharts } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { useEffect, useRef } from 'react'
import type { Result } from '../api'
import { formatMoney } from '../format'

registerCharts([LineChart, GridComponent, TooltipComponent, CanvasRenderer])

export default function EquityChart({ points }: Readonly<{ points: Result['equity'] }>) {
  const { t, language } = useLanguage()
  const container = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const element = container.current
    if (!element) return

    const chart = init(element)
    const axisNumber = new Intl.NumberFormat(language, { maximumFractionDigits: 2 })
    const applyTheme = () => {
      const css = getComputedStyle(element)
      const axis = css.getPropertyValue('--aq-color-chart-axis').trim()
      const grid = css.getPropertyValue('--aq-color-chart-grid').trim()
      const line = css.getPropertyValue('--aq-color-chart-equity').trim()
      chart.setOption({
      animation: false,
      grid: { top: 19, right: 24, bottom: 12, left: 4, outerBoundsMode: 'same' },
      tooltip: {
        trigger: 'axis',
        renderMode: 'richText',
        confine: true,
        backgroundColor: css.getPropertyValue('--aq-color-surface').trim(),
        borderColor: grid,
        textStyle: { color: css.getPropertyValue('--aq-color-text').trim() },
        valueFormatter: (value: number) => formatMoney(value),
      },
      xAxis: {
        type: 'category',
        boundaryGap: false,
        data: points.map((point) => point.trading_date),
        axisTick: { show: false },
        axisLabel: { color: axis, hideOverlap: true },
        axisLine: { lineStyle: { color: grid } },
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { color: axis, formatter: (value: number) => axisNumber.format(value) },
        splitLine: { lineStyle: { color: grid, type: 'dashed' } },
      },
      series: [{
        type: 'line',
        name: t("净值"),
        data: points.map((point) => Number(point.equity)),
        lineStyle: { color: line, width: 2 },
        itemStyle: { color: line },
        areaStyle: { color: new graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: line }, { offset: 1, color: 'transparent' }]), opacity: 0.36 },
        symbolSize: 8,
        showSymbol: points.length <= 30,
      }],
      })
    }
    applyTheme()
    const theme = new MutationObserver(applyTheme)
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    const resize = new ResizeObserver(() => chart.resize())
    resize.observe(element)
    return () => {
      resize.disconnect()
      theme.disconnect()
      chart.dispose()
    }
  }, [points, language])

  return <div ref={container} className="equity-chart" aria-hidden="true" />
}
