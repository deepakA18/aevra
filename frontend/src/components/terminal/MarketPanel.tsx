import type { ReactNode } from "react";
import { ChartNoAxesCombined, Table2 } from "lucide-react";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";

export function MarketPanel({
  picker,
  chart,
  chain,
}: {
  picker: ReactNode;
  chart: ReactNode;
  chain: ReactNode;
}) {
  return (
    <Tabs
      defaultValue="chart"
      render={<section />}
      className="panel market-panel gap-0"
    >
      <div className="market-toolbar">
        <h1 className="sr-only">Trade options</h1>
        {picker}
        <TabsList
          activateOnFocus
          aria-label="Market view"
          className="market-tabs"
        >
          <TabsTab value="chart">
            <ChartNoAxesCombined size={15} /> Chart
          </TabsTab>
          <TabsTab value="strikes">
            <Table2 size={15} /> Strikes
          </TabsTab>
        </TabsList>
      </div>
      <TabsPanel value="chart" keepMounted>
        {chart}
      </TabsPanel>
      <TabsPanel value="strikes" keepMounted>
        {chain}
      </TabsPanel>
    </Tabs>
  );
}
