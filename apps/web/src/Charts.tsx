import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import {
  LineChart,
  BarChart,
  CandlestickChart,
  ScatterChart,
} from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkPointComponent,
  MarkLineComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";
import type { BatchEntry } from "./api";

echarts.use([
  LineChart,
  BarChart,
  CandlestickChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkPointComponent,
  MarkLineComponent,
  CanvasRenderer,
]);
export const colors = [
  "#217b8b",
  "#df7448",
  "#8b79a5",
  "#bb9d4a",
  "#7a8a90",
  "#dd677c",
  "#40accd",
];

export function Chart({
  option,
  label,
  height = 300,
}: {
  option: EChartsCoreOption;
  label: string;
  height?: number;
}) {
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
    <div
      ref={element}
      className="chart"
      style={{ height }}
      role="img"
      aria-label={label}
    />
  );
}

export function EquityChart({
  entries,
}: {
  entries: Pick<BatchEntry, "team_name" | "metrics" | "equity">[];
}) {
  const available = entries.filter(
    (entry) => entry.metrics && entry.equity.length,
  );
  if (!available.length)
    return (
      <div className="chart-empty">测试完成后，各队收益曲线将在这里展示</div>
    );
  return (
    <Chart
      label="各队测试集累计收益曲线"
      option={{
        color: colors,
        animation: false,
        grid: { left: 54, right: 22, top: 32, bottom: 64 },
        tooltip: {
          trigger: "axis",
          renderMode: "richText",
          valueFormatter: (value: unknown) => `${Number(value).toFixed(2)}%`,
        },
        legend: {
          bottom: 0,
          icon: "roundRect",
          itemWidth: 12,
          itemHeight: 4,
          textStyle: { fontSize: 11, color: "#63736d" },
        },
        xAxis: {
          type: "category",
          data: available[0].equity.map((point) => point.trading_date.slice(5)),
          boundaryGap: false,
          axisLine: { lineStyle: { color: "#e5ebe7" } },
          axisTick: { show: false },
          axisLabel: { color: "#85918b", fontSize: 10 },
        },
        yAxis: {
          type: "value",
          axisLabel: { formatter: "{value}%", color: "#85918b", fontSize: 10 },
          splitLine: { lineStyle: { color: "#edf1ee", type: "dashed" } },
        },
        series: available.map((entry) => ({
          name: entry.team_name,
          type: "line",
          symbol: "none",
          smooth: false,
          lineStyle: { width: 2.5 },
          emphasis: { focus: "series" },
          data: entry.equity.map((point) =>
            Number(
              (
                (Number(point.equity) / Number(entry.metrics!.initial_cash) -
                  1) *
                100
              ).toFixed(4),
            ),
          ),
        })),
      }}
    />
  );
}

export function ReturnChart({ entries }: { entries: BatchEntry[] }) {
  const available = entries.filter((entry) => entry.metrics);
  if (!available.length)
    return <div className="chart-empty small">等待测试结果</div>;
  return (
    <Chart
      label="各队净收益率对比"
      height={240}
      option={{
        animation: false,
        grid: { left: 112, right: 48, top: 12, bottom: 28 },
        tooltip: {
          trigger: "axis",
          renderMode: "richText",
          valueFormatter: (value: unknown) => `${Number(value).toFixed(2)}%`,
        },
        xAxis: {
          type: "value",
          axisLabel: { formatter: "{value}%", color: "#85918b", fontSize: 10 },
          splitLine: { lineStyle: { color: "#edf1ee" } },
        },
        yAxis: {
          type: "category",
          inverse: true,
          data: available.map((entry) => entry.team_name),
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: "#63736d", fontSize: 11 },
        },
        series: [
          {
            type: "bar",
            barWidth: 14,
            label: {
              show: true,
              position: "right",
              color: "#63736d",
              formatter: "{c}%",
            },
            data: available.map((entry, index) => ({
              value: Number(
                (Number(entry.metrics!.net_return) * 100).toFixed(2),
              ),
              itemStyle: {
                color: colors[index % colors.length],
                borderRadius: [0, 3, 3, 0],
              },
            })),
          },
        ],
      }}
    />
  );
}
