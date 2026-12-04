import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { PayoffPreview } from "./Charts";
import {
  currency,
  settlement,
  entryBreakeven,
  fmt,
  grossClosePrice,
  price,
  title,
  valid,
  type Analytics,
  type ModelGreeks,
  type Row,
} from "./model";

const tabs = ["Payoff", "Greeks", "Info"] as const;
const signed = new Intl.NumberFormat("en-US", {
  maximumSignificantDigits: 4,
  signDisplay: "exceptZero",
});
const localTime = (timestamp: number) =>
  new Date(timestamp * 1000).toLocaleString();

const metrics = [
  ["delta", "Delta", "Change in position value per $1 underlying move"],
  ["gamma", "Gamma", "Change in delta per $1 underlying move"],
  ["vega", "Vega", "Change in position value per volatility point"],
  [
    "theta",
    "Theta",
    "Daily model decay at fixed spot and volatility, before funding",
  ],
  ["rho", "Rho", "Unavailable in the fixed zero-rate model"],
  ["volga", "Volga", "Change in vega per volatility point"],
  ["vanna", "Vanna", "Change in delta per volatility point"],
] as const;

type Props = {
  row: Row;
  quantity: number;
  analytics: Analytics | null;
  now: number;
};

function Greeks({ row, quantity, analytics }: Props) {
  if (!Number.isSafeInteger(quantity) || quantity <= 0)
    return <p className="empty">Enter a positive whole quantity.</p>;
  const quoted = analytics?.greeks[row.address];
  // Market and analytics polls are independent. Keep the sample's own timestamp
  // across quote updates, but discard pre-redemption sensitivities after a touch.
  const observed =
    quoted && (!row.touched || quoted.observed === row.observed)
      ? quoted
      : null;
  const sample: ModelGreeks | undefined =
    observed ??
    (row.touched ? undefined : analytics?.indicative_greeks?.[row.address]);
  if (!sample)
    return <p className="empty">Awaiting model data for this contract.</p>;
  const timestamp = observed?.observed ?? analytics?.model_time;
  return (
    <>
      <dl className="greek-grid">
        {metrics.map(([key, name, description]) => {
          const perUnit = key === "rho" ? undefined : sample[key];
          const value = perUnit == null ? NaN : perUnit * quantity;
          return (
            <div key={key} title={description}>
              <dt>{name}</dt>
              <dd>{Number.isFinite(value) ? signed.format(value) : "—"}</dd>
            </div>
          );
        })}
      </dl>
      <p className="note">
        Long {quantity} {quantity === 1 ? "contract" : "contracts"}, based on{" "}
        {observed ? "the series observation" : analytics?.model_source === "mark" ? "the Phoenix mark estimate" : analytics?.model_source === "oracle" ? "the Phoenix oracle estimate" : "the indicative hourly close"}
        {timestamp ? " at " + localTime(timestamp) : ""}
      </p>
      <p className="note">
        Theta excludes funding. Rho is unavailable at the model’s fixed rate.
      </p>
    </>
  );
}

function ContractInfo({ row, analytics, now }: Omit<Props, "quantity">) {
  const observed = row.observed > 0;
  const breakeven = entryBreakeven(row);
  const spot = row.spot / 1e6;
  const distance = breakeven === undefined ? undefined : breakeven - spot;
  const quoteOpen = valid(row, now) && row.revision > 0 && row.capacity > 0;
  const fields = [
    ["Strike", "$" + fmt(row.strike)],
    ...(row.cap ? [["Call ceiling", "$" + fmt(row.cap)]] : []),
    ["Expiry", "None"],
    ...(row.inverse ? [["Settlement", currency(row)], ["Call upside (USD)", "Uncapped"]] : []),
    ["Settlement reference", row.prop ? "Phoenix Perps Mark" : "Phoenix oracle"],
    ["Underlying reference", observed ? "$" + price(spot) : "—"],
    ["Last mark", observed ? "$" + fmt(row.mark) : "—"],
    [
      "Model volatility",
      analytics?.model_vol != null
        ? (analytics.model_vol * 100).toFixed(1) + "%"
        : "—",
    ],
    [
      "Gross close / contract",
      observed ? settlement(row.native_close ?? grossClosePrice(row), row) : "—",
    ],
    [
      "Last ask / contract",
      observed && row.revision ? settlement(row.native_ask ?? row.ask, row) : "—",
    ],
    [
      "Move to breakeven",
      distance !== undefined && spot > 0
        ? signed.format(distance) +
          " USD (" +
          signed.format((distance / spot) * 100) +
          "%)"
        : "—",
    ],
    [
      "Opening quote",
      row.touched ? "Redemption only" : quoteOpen ? "Available" : "Paused",
    ],
    ["Observed", observed ? localTime(row.observed) : "—"],
  ];
  return (
    <>
      <dl className="ledger contract-info">
        {fields.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className="note">
        Breakeven uses the last ask and excludes funding and fees.
      </p>
    </>
  );
}

export function PayoffPanel(props: Props) {
  return (
    <Tabs
      defaultValue="Payoff"
      render={<section />}
      className="panel payoff-panel gap-0"
      aria-label="Contract analysis"
    >
      <div className="analysis-heading">
        <TabsList
          activateOnFocus
          variant="underline"
          className="underline-tabs"
          aria-label="Contract analysis"
        >
          {tabs.map((tab) => (
            <TabsTab key={tab} value={tab}>
              {tab}
            </TabsTab>
          ))}
        </TabsList>
        <small>{title(props.row)}</small>
      </div>
      <TabsPanel value="Payoff">
        <PayoffPreview {...props} />
      </TabsPanel>
      <TabsPanel value="Greeks">
        <Greeks {...props} />
      </TabsPanel>
      <TabsPanel value="Info">
        <ContractInfo {...props} />
      </TabsPanel>
    </Tabs>
  );
}
