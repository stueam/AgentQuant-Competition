import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import * as echarts from "echarts/core";
import {
  LineChart,
  CandlestickChart,
  ScatterChart,
} from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  MarkPointComponent,
  MarkLineComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";

echarts.use([
  LineChart,
  CandlestickChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  MarkPointComponent,
  MarkLineComponent,
  CanvasRenderer,
]);

function readReplayPalette(element: HTMLElement) {
  const style = getComputedStyle(element);
  const color = (token: string) => style.getPropertyValue(token).trim();
  return {
    axis: color("--aq-color-chart-axis"),
    grid: color("--aq-color-chart-grid"),
    surface: color("--aq-color-surface"),
    text: color("--aq-color-text"),
    price: color("--replay-price"),
    profit: color("--replay-profit-line"),
    buy: color("--replay-buy"),
    sell: color("--replay-sell"),
    cursor: color("--replay-cursor"),
  };
}

export function useReplayPalette(ref: RefObject<HTMLDivElement | null>) {
  const [palette, setPalette] = useState<ReturnType<typeof readReplayPalette>>();
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const updatePalette = () => setPalette(readReplayPalette(element));
    const observer = new MutationObserver(updatePalette);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    updatePalette();

    return () => observer.disconnect();
  }, [ref]);
  return palette;
}

export function Chart({
  option,
  label,
  height = 300,
}: Readonly<{
  option: EChartsCoreOption;
  label: string;
  height?: number;
}>) {
  const element = useRef<HTMLDivElement>(null);
  const instance = useRef<ReturnType<typeof echarts.init> | null>(null);
  useEffect(() => {
    const chart = echarts.init(element.current!);
    instance.current = chart;
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(element.current!);
    return () => {
      observer.disconnect();
      chart.dispose();
      instance.current = null;
    };
  }, []);
  useEffect(() => {
    instance.current?.setOption(option, { replaceMerge: ["series"] });
  }, [option]);
  return (
    <figure aria-label={label}>
      <div ref={element} className="chart" style={{ height }} aria-hidden="true" />
    </figure>
  );
}
