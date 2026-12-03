import {
  ResponsiveContainer,
  ComposedChart,
  Area,
  ReferenceDot,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
} from "recharts";
import { price } from "./model";

export type Point = { x: number; value: number | null; protected?: number };
export default function Plot({
  points,
  scenario = false,
  payoff = false,
  label,
  spot,
  breakeven,
}: {
  points: Point[];
  scenario?: boolean;
  payoff?: boolean;
  label: string;
  spot?: number;
  breakeven?: number;
}) {
  const axis = { fontSize: 11, fill: "var(--desk-muted)" };
  const multiDay = !scenario && !payoff && points.length > 25;
  const xLabel = (n: number) =>
    scenario || payoff
      ? "$" + price(n)
      : new Date(n * 1000).toLocaleTimeString([], {
          hour: "2-digit",
          ...(multiDay
            ? ({ month: "short", day: "numeric" } as const)
            : ({ minute: "2-digit" } as const)),
        });
  return (
    <div className="plot" role="img" aria-label={label}>
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart
          data={points}
          margin={{ top: 12, right: 12, left: 4, bottom: 0 }}
        >
          <CartesianGrid
            stroke="var(--desk-line)"
            vertical={false}
            strokeDasharray="3 5"
          />
          <XAxis
            dataKey="x"
            type="number"
            domain={["dataMin", "dataMax"]}
            ticks={
              scenario || payoff
                ? undefined
                : points
                    .filter((_, i) => i % ((points.length - 1) / 4) === 0)
                    .map((p) => p.x)
            }
            tickFormatter={xLabel}
            tick={axis}
            axisLine={false}
            tickLine={false}
            minTickGap={34}
          />
          <YAxis
            orientation="right"
            width={70}
            tickFormatter={(n) => price(n)}
            tick={axis}
            domain={["auto", "auto"]}
            axisLine={false}
            tickLine={false}
          />
          {payoff && (
            <ReferenceLine
              y={0}
              stroke="var(--desk-muted)"
              strokeDasharray="4 4"
            />
          )}
          <Tooltip
            labelFormatter={(n) =>
              scenario || payoff
                ? "Scenario spot " + xLabel(Number(n))
                : new Date(Number(n) * 1000).toLocaleString()
            }
            formatter={(v: number) => "$" + price(v)}
            contentStyle={{
              background: "var(--desk-panel)",
              border: "1px solid var(--desk-line)",
              fontSize: 12,
            }}
          />
          {payoff ? (
            <>
              <Area
                dataKey="profit"
                name="Profit"
                type="linear"
                baseValue={0}
                stroke="var(--desk-gain)"
                fill="var(--desk-gain)"
                fillOpacity={0.12}
                strokeWidth={2}
                isAnimationActive={false}
              />
              <Area
                dataKey="loss"
                name="Loss"
                type="linear"
                baseValue={0}
                stroke="var(--desk-loss)"
                fill="var(--desk-loss)"
                fillOpacity={0.14}
                strokeWidth={2}
                isAnimationActive={false}
              />
              {spot !== undefined && (
                <ReferenceLine
                  x={spot}
                  stroke="var(--desk-muted)"
                  strokeDasharray="3 3"
                  label={{
                    value: "Ref.",
                    position: "insideTopRight",
                    fill: "var(--desk-muted)",
                    fontSize: 10,
                  }}
                />
              )}
              {breakeven !== undefined && (
                <ReferenceDot
                  x={breakeven}
                  y={0}
                  r={3.5}
                  fill="var(--desk-ink)"
                  stroke="var(--desk-panel)"
                />
              )}
            </>
          ) : (
            <Line
              type="linear"
              dataKey="value"
              name={scenario ? "SOL holdings" : "Phoenix perp mark"}
              dot={false}
              isAnimationActive={false}
              stroke={scenario ? "var(--desk-muted)" : "var(--desk-chart)"}
              strokeDasharray={scenario ? "5 4" : undefined}
              strokeWidth={2}
            />
          )}
          {scenario && (
            <Line
              type="linear"
              dataKey="protected"
              name="With put"
              dot={false}
              isAnimationActive={false}
              stroke="var(--desk-chart)"
              strokeWidth={2.5}
            />
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
