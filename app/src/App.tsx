import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ArrowUpRight,
  Github,
  Lock,
  RefreshCw,
  ShieldAlert,
  Unlock,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  type DecisionItem,
  type PortfolioData,
  type PositionItem,
  type SnapshotPoint,
  fetchDecisions,
  fetchPortfolio,
  fetchPositions,
  fetchSnapshots,
  setKillSwitch,
  verifyAdminKey,
} from "@/lib/api";
import {
  cn,
  formatChartTime,
  formatCurrency,
  formatSignedCurrency,
  formatSignedPercent,
  formatTimestamp,
} from "@/lib/utils";

type DecisionFilter = "all" | "approved" | "rejected";

const STARTING_EQUITY = 100000;

const GUARDRAIL_LABELS: Record<string, string> = {
  kill_switch_off: "Kill switch active",
  daily_trade_cap: "Daily trade cap",
  actionable: "Hold signal",
  qty_positive: "Zero quantity",
  position_limit: "Position limit",
  cash_available: "Insufficient cash",
  sell_shares_available: "Insufficient shares",
  trend_filter: "Downtrend filter",
  cooldown_clear: "Stop-loss cooldown",
};

const FILTER_LABELS: Record<DecisionFilter, string> = {
  all: "All",
  approved: "Approved",
  rejected: "Rejected",
};

const ACTION_LABELS: Record<DecisionItem["action"], string> = {
  buy: "Buy",
  sell: "Sell",
  hold: "Hold",
};

interface ChartPoint extends SnapshotPoint {
  label: string;
}

function buildNiceScale(values: number[]): { domain: [number, number]; ticks: number[] } {
  if (values.length === 0) {
    return { domain: [99000, 101000], ticks: [99000, 100000, 101000] };
  }
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const rawSpan = Math.max(maxVal - minVal, 800);
  const roughStep = rawSpan / 4;
  const magnitude = Math.pow(10, Math.floor(Math.log10(roughStep)));
  const residual = roughStep / magnitude;
  const niceFactor =
    residual <= 1 ? 1 : residual <= 2 ? 2 : residual <= 2.5 ? 2.5 : residual <= 5 ? 5 : 10;
  const step = niceFactor * magnitude;
  const low = Math.floor((minVal - step * 0.25) / step) * step;
  const high = Math.ceil((maxVal + step * 0.25) / step) * step;
  const ticks: number[] = [];
  for (let v = low; v <= high + step * 0.01; v += step) {
    ticks.push(Math.round(v));
  }
  return { domain: [low, high], ticks };
}

function BrandMark() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 18 18"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <path
        d="M2.5 13V9.5M7 13V6.5M11.5 13V8"
        stroke="#ededed"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <circle cx="15" cy="5.5" r="2" fill="#e0a458" />
    </svg>
  );
}

interface EquityTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: ChartPoint }>;
  showBenchmark?: boolean;
}

function EquityTooltip({ active, payload, showBenchmark = false }: EquityTooltipProps) {
  if (!active || !payload || payload.length === 0) {
    return null;
  }
  const point = payload[0].payload;
  const pnlUp = point.pnl >= 0;
  const benchPnl = point.benchmark_pnl ?? null;

  return (
    <div className="rounded-control border border-white/[0.12] bg-surface-card px-3 py-2 text-xs">
      <div className="font-mono text-ink-muted">{formatTimestamp(point.ts)}</div>
      <div className="mt-2 space-y-1 font-mono tabular-nums">
        <div className="flex items-center justify-between gap-6">
          <span className="text-ink-secondary">Equity</span>
          <span className="font-medium text-ink-primary">{formatCurrency(point.equity)}</span>
        </div>
        <div className="flex items-center justify-between gap-6">
          <span className="text-ink-secondary">Total P&amp;L</span>
          <span className={pnlUp ? "text-signal-positive" : "text-signal-negative"}>
            {formatSignedCurrency(point.pnl)}
          </span>
        </div>
        {showBenchmark && point.benchmark_equity != null && (
          <div className="flex items-center justify-between gap-6 border-t border-white/[0.06] pt-1">
            <span className="text-ink-muted">S&amp;P 500</span>
            <span className="text-ink-secondary">
              {formatCurrency(point.benchmark_equity)}
              {benchPnl != null && (
                <span className="ml-1.5 text-ink-muted">
                  ({formatSignedPercent((benchPnl / STARTING_EQUITY) * 100)})
                </span>
              )}
            </span>
          </div>
        )}
        <div className="flex items-center justify-between gap-6">
          <span className="text-ink-secondary">Cash</span>
          <span className="text-ink-secondary">{formatCurrency(point.cash)}</span>
        </div>
      </div>
    </div>
  );
}

export function App() {
  const [portfolio, setPortfolio] = useState<PortfolioData | null>(null);
  const [positions, setPositions] = useState<PositionItem[]>([]);
  const [decisions, setDecisions] = useState<DecisionItem[]>([]);
  const [snapshots, setSnapshots] = useState<SnapshotPoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [togglingKill, setTogglingKill] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<DecisionFilter>("all");
  const [showBenchmark, setShowBenchmark] = useState(true);
  const [adminKey, setAdminKey] = useState<string>(
    () => window.sessionStorage.getItem("nf_admin_key") ?? ""
  );
  const [showUnlock, setShowUnlock] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [verifyingKey, setVerifyingKey] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const isAdmin = adminKey.length > 0;

  const loadAll = useCallback(async (isInitial = false) => {
    if (isInitial) {
      setLoading(true);
    } else {
      setRefreshing(true);
    }
    try {
      const [p, pos, dec, snaps] = await Promise.all([
        fetchPortfolio(),
        fetchPositions(),
        fetchDecisions(150),
        fetchSnapshots(200),
      ]);
      setPortfolio(p);
      setPositions(pos);
      setDecisions(dec);
      setSnapshots(snaps);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to connect to the trading service"
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadAll(true);
    const id = window.setInterval(() => {
      void loadAll(false);
    }, 15000);
    return () => window.clearInterval(id);
  }, [loadAll]);

  const handleToggleKillSwitch = async (next: boolean) => {
    if (!adminKey) {
      return;
    }
    setTogglingKill(true);
    try {
      const res = await setKillSwitch(next, adminKey);
      setPortfolio((prev) => (prev ? { ...prev, kill_switch: res.on } : prev));
      setError(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update kill switch";
      if (msg === "Invalid admin key") {
        window.sessionStorage.removeItem("nf_admin_key");
        setAdminKey("");
      }
      setError(msg);
    } finally {
      setTogglingKill(false);
    }
  };

  const handleUnlockSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const candidate = keyInput.trim();
    if (!candidate) {
      return;
    }
    setVerifyingKey(true);
    setAuthError(null);
    try {
      await verifyAdminKey(candidate);
      window.sessionStorage.setItem("nf_admin_key", candidate);
      setAdminKey(candidate);
      setKeyInput("");
      setShowUnlock(false);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Invalid admin key");
    } finally {
      setVerifyingKey(false);
    }
  };

  const handleLock = () => {
    window.sessionStorage.removeItem("nf_admin_key");
    setAdminKey("");
    setShowUnlock(false);
    setAuthError(null);
  };

  const filteredDecisions = useMemo(() => {
    if (filter === "approved") {
      return decisions.filter((d) => d.approved);
    }
    if (filter === "rejected") {
      return decisions.filter((d) => !d.approved);
    }
    return decisions;
  }, [decisions, filter]);

  const approvedCount = useMemo(
    () => decisions.filter((d) => d.approved).length,
    [decisions]
  );

  const chartData = useMemo<ChartPoint[]>(() => {
    const first = snapshots[0]?.ts;
    const last = snapshots[snapshots.length - 1]?.ts;
    const multiDay =
      Boolean(first && last) &&
      Math.abs(new Date(last!).getTime() - new Date(first!).getTime()) > 24 * 60 * 60 * 1000;
    return snapshots.map((s) => ({
      ...s,
      label: formatChartTime(s.ts, multiDay),
    }));
  }, [snapshots]);

  const yScale = useMemo(() => {
    if (chartData.length === 0) {
      return buildNiceScale([]);
    }
    const vals = chartData.map((d) => d.equity).concat(STARTING_EQUITY);
    if (showBenchmark) {
      for (const d of chartData) {
        if (d.benchmark_equity != null) {
          vals.push(d.benchmark_equity);
        }
      }
    }
    return buildNiceScale(vals);
  }, [chartData, showBenchmark]);

  const totalMarketValue = useMemo(
    () => positions.reduce((acc, p) => acc + p.market_value, 0),
    [positions]
  );

  const totalUnrealizedPnl = useMemo(
    () => positions.reduce((acc, p) => acc + p.unrealized_pnl, 0),
    [positions]
  );

  const equityBase = portfolio?.equity && portfolio.equity > 0 ? portfolio.equity : STARTING_EQUITY;
  const deployedPct = Math.min(100, Math.max(0, (totalMarketValue / equityBase) * 100));
  const approvalRate = decisions.length > 0 ? Math.round((approvedCount / decisions.length) * 100) : 0;

  const killSwitchOn = portfolio?.kill_switch ?? false;
  const pnlPositive = (portfolio?.pnl ?? 0) >= 0;
  const unrealizedPositive = totalUnrealizedPnl >= 0;
  const strokeColor = pnlPositive ? "#4cc38a" : "#e5484d";

  return (
    <div className="min-h-screen bg-surface-page text-ink-primary">
      <header className="sticky top-0 z-20 border-b border-white/[0.08] bg-surface-deep/95 backdrop-blur-sm">
        <div className="mx-auto flex min-h-16 max-w-[1440px] flex-wrap items-center justify-between gap-4 px-6 py-3">
          <div className="flex items-center gap-3">
            <BrandMark />
            <span className="text-base font-medium leading-none tracking-[-0.01em] text-ink-primary">
              NewsFlow
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex h-9 items-center gap-3 rounded-control border border-white/[0.08] bg-surface-card px-3">
              <span className="flex items-center gap-2 text-[13px]">
                <span
                  className={cn(
                    "h-2 w-2 rounded-full",
                    killSwitchOn ? "bg-signal-negative" : "bg-signal-positive"
                  )}
                  aria-hidden="true"
                />
                <span className={killSwitchOn ? "text-signal-negative" : "text-ink-primary"}>
                  {killSwitchOn ? "Trading halted" : "Trading active"}
                </span>
              </span>

              <span className="h-4 w-px bg-white/[0.08]" aria-hidden="true" />

              {isAdmin ? (
                <div className="flex items-center gap-2">
                  <Switch
                    aria-label="Toggle execution kill switch"
                    checked={killSwitchOn}
                    disabled={togglingKill || loading}
                    onCheckedChange={handleToggleKillSwitch}
                  />
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={handleLock}
                    title="Lock owner controls"
                    aria-label="Lock owner controls"
                    className="h-7 w-7 text-ink-muted hover:text-ink-primary"
                  >
                    <Unlock className="h-4 w-4" strokeWidth={1.5} />
                  </Button>
                </div>
              ) : (
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => {
                    setShowUnlock((prev) => !prev);
                    setAuthError(null);
                  }}
                  title="Unlock owner controls"
                  aria-label="Unlock owner controls"
                  className="h-7 w-7 text-ink-muted hover:text-ink-primary"
                >
                  <Lock className="h-4 w-4" strokeWidth={1.5} />
                </Button>
              )}
            </div>

            {showUnlock && !isAdmin && (
              <form
                onSubmit={(e) => void handleUnlockSubmit(e)}
                className="flex items-center gap-2"
              >
                <input
                  type="password"
                  value={keyInput}
                  onChange={(e) => setKeyInput(e.target.value)}
                  placeholder="Admin key"
                  autoComplete="off"
                  className="h-9 w-40 rounded-control border border-white/[0.12] bg-surface-card px-3 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-signal-accent/70 focus:outline-none"
                />
                <Button
                  type="submit"
                  size="default"
                  variant="secondary"
                  disabled={verifyingKey}
                >
                  Unlock
                </Button>
              </form>
            )}

            <a
              href="https://github.com/terrykn/news-trading-platform"
              target="_blank"
              rel="noreferrer"
              className="inline-flex h-9 items-center gap-2 rounded-control border border-white/[0.08] bg-transparent px-3 text-[13px] font-normal text-ink-secondary transition-[color,background-color,border-color] duration-150 ease-desk hover:border-white/[0.14] hover:bg-surface-raised hover:text-ink-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal-accent/70"
            >
              <Github className="h-4 w-4 text-ink-muted" strokeWidth={1.5} />
              GitHub
            </a>

            <Button
              variant="outline"
              size="default"
              onClick={() => void loadAll(false)}
              disabled={refreshing}
              className="gap-2"
            >
              <RefreshCw
                className={cn("h-4 w-4 text-ink-muted", refreshing && "animate-spin")}
                strokeWidth={1.5}
              />
              Sync
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1440px] space-y-6 px-6 py-8 animate-desk-enter">
        <div className="flex flex-wrap items-baseline justify-between gap-4">
          <div>
            <h1 className="text-[28px] font-normal leading-8 tracking-[-0.015em] text-ink-primary">
              Portfolio overview
            </h1>
            <p className="mt-1 text-[13px] text-ink-muted">
              Automated paper equity account driven by incoming financial news
            </p>
          </div>
          <div className="flex items-center gap-3 font-mono text-xs text-ink-muted tabular-nums">
            <span>Account {portfolio?.account ?? "main"}</span>
            <span aria-hidden="true">·</span>
            <span>Updated {formatTimestamp(portfolio?.ts ?? null)}</span>
          </div>
        </div>

        {authError && (
          <div className="rounded-card border border-signal-negative/30 bg-signal-negative/[0.08] px-4 py-3 font-mono text-xs text-signal-negative">
            {authError}
          </div>
        )}

        {killSwitchOn && (
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-card border border-signal-negative/30 bg-signal-negative/[0.08] px-5 py-3 text-[13px] text-ink-primary">
            <div className="flex items-center gap-3">
              <ShieldAlert
                className="h-4 w-4 shrink-0 text-signal-negative"
                strokeWidth={1.5}
              />
              <span>
                Trading is paused. All incoming trade proposals are blocked until trading resumes.
              </span>
            </div>
            {isAdmin && (
              <Button
                variant="outline"
                size="sm"
                className="border-signal-negative/35 text-ink-primary hover:bg-signal-negative/15"
                onClick={() => void handleToggleKillSwitch(false)}
                disabled={togglingKill}
              >
                Resume trading
              </Button>
            )}
          </div>
        )}

        {error && (
          <div className="rounded-card border border-signal-negative/30 bg-signal-negative/[0.08] px-4 py-3 font-mono text-xs text-signal-negative">
            {error}
          </div>
        )}

        <section
          aria-label="Portfolio summary"
          className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4"
        >
          <Card>
            <CardContent className="p-5">
              <div className="text-[13px] text-ink-secondary">Total equity</div>
              <div className="mt-3 font-mono text-[28px] font-medium leading-none tabular-nums text-ink-primary">
                {portfolio ? formatCurrency(portfolio.equity) : "—"}
              </div>
              <div className="mt-3 font-mono text-xs tabular-nums">
                {portfolio ? (
                  <>
                    <span className={pnlPositive ? "text-signal-positive" : "text-signal-negative"}>
                      {formatSignedCurrency(portfolio.pnl)} ({formatSignedPercent(portfolio.pnl_pct)})
                    </span>
                    <span className="text-ink-muted"> vs {formatCurrency(STARTING_EQUITY)}</span>
                  </>
                ) : (
                  <span className="text-ink-muted">Baseline {formatCurrency(STARTING_EQUITY)}</span>
                )}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-5">
              <div className="text-[13px] text-ink-secondary">Available cash</div>
              <div className="mt-3 font-mono text-[28px] font-medium leading-none tabular-nums text-ink-primary">
                {portfolio ? formatCurrency(portfolio.cash) : "—"}
              </div>
              <div className="mt-3 font-mono text-xs tabular-nums text-ink-muted">
                {formatCurrency(totalMarketValue)} invested · {deployedPct.toFixed(1)}% deployed
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-5">
              <div className="text-[13px] text-ink-secondary">Open positions</div>
              <div className="mt-3 font-mono text-[28px] font-medium leading-none tabular-nums text-ink-primary">
                {positions.length}
              </div>
              <div className="mt-3 font-mono text-xs tabular-nums">
                {positions.length > 0 ? (
                  <>
                    <span className="text-ink-muted">Unrealized </span>
                    <span
                      className={
                        unrealizedPositive ? "text-signal-positive" : "text-signal-negative"
                      }
                    >
                      {formatSignedCurrency(totalUnrealizedPnl)}
                    </span>
                  </>
                ) : (
                  <span className="text-ink-muted">No active holdings</span>
                )}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-5">
              <div className="text-[13px] text-ink-secondary">Approved decisions</div>
              <div className="mt-3 font-mono text-[28px] font-medium leading-none tabular-nums text-ink-primary">
                <span>{approvedCount}</span>
                <span className="mx-1.5 font-normal text-ink-muted">/</span>
                <span className="font-normal text-ink-secondary">{decisions.length}</span>
              </div>
              <div className="mt-3 font-mono text-xs tabular-nums text-ink-muted">
                {decisions.length > 0
                  ? `${approvalRate}% passed risk guardrails`
                  : "No decisions recorded"}
              </div>
            </CardContent>
          </Card>
        </section>

        <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="space-y-6 lg:col-span-8">
            <Card>
              <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-4 pb-4">
                <div>
                  <CardTitle>Equity history</CardTitle>
                  <p className="mt-1 text-xs text-ink-muted">
                    Portfolio valuation against {formatCurrency(STARTING_EQUITY)} starting capital
                  </p>
                </div>
                <div className="flex items-center gap-3">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={showBenchmark}
                    onClick={() => setShowBenchmark((prev) => !prev)}
                    className={cn(
                      "inline-flex items-center gap-2 rounded-control border px-2.5 py-1 font-mono text-xs transition-[color,background-color,border-color] duration-150 ease-desk focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal-accent/70",
                      showBenchmark
                        ? "border-white/[0.14] bg-surface-raised text-ink-primary"
                        : "border-white/[0.06] bg-transparent text-ink-muted hover:border-white/[0.12] hover:text-ink-secondary"
                    )}
                  >
                    <span
                      className={cn(
                        "h-0 w-3.5 border-t border-dashed",
                        showBenchmark ? "border-white/60" : "border-white/25"
                      )}
                      aria-hidden="true"
                    />
                    S&amp;P 500
                  </button>
                  <span className="shrink-0 font-mono text-xs tabular-nums text-ink-muted">
                    {snapshots.length} {snapshots.length === 1 ? "snapshot" : "snapshots"}
                  </span>
                </div>
              </CardHeader>
              <CardContent>
                <div className="h-[320px] w-full">
                  {chartData.length > 0 ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={chartData}
                        margin={{ top: 12, right: 24, left: 4, bottom: 4 }}
                      >
                        <defs>
                          <linearGradient id="equityAreaFill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor={strokeColor} stopOpacity={0.18} />
                            <stop offset="100%" stopColor={strokeColor} stopOpacity={0} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid
                          stroke="rgba(237, 237, 237, 0.06)"
                          vertical={false}
                        />
                        <XAxis
                          dataKey="label"
                          minTickGap={56}
                          padding={{ left: 4, right: 12 }}
                          dy={8}
                          tick={{
                            fill: "#85858b",
                            fontSize: 12,
                            fontFamily: "IBM Plex Mono, monospace",
                          }}
                          axisLine={{ stroke: "rgba(237, 237, 237, 0.08)" }}
                          tickLine={false}
                        />
                        <YAxis
                          domain={yScale.domain}
                          ticks={yScale.ticks}
                          tickFormatter={(v: number) =>
                            `$${Math.round(v).toLocaleString("en-US")}`
                          }
                          tick={{
                            fill: "#85858b",
                            fontSize: 12,
                            fontFamily: "IBM Plex Mono, monospace",
                          }}
                          axisLine={false}
                          tickLine={false}
                          width={76}
                        />
                        <ReferenceLine
                          y={STARTING_EQUITY}
                          stroke="rgba(237, 237, 237, 0.18)"
                          strokeDasharray="4 4"
                        />
                        <Tooltip
                          cursor={{
                            stroke: "rgba(224, 164, 88, 0.45)",
                            strokeWidth: 1,
                          }}
                          content={<EquityTooltip showBenchmark={showBenchmark} />}
                        />
                        {showBenchmark && (
                          <Area
                            type="monotone"
                            dataKey="benchmark_equity"
                            stroke="rgba(237, 237, 237, 0.36)"
                            strokeWidth={1.35}
                            strokeDasharray="4 4"
                            fill="none"
                            dot={false}
                            activeDot={{
                              r: 3,
                              fill: "rgba(237, 237, 237, 0.65)",
                              stroke: "#19191b",
                              strokeWidth: 1.5,
                            }}
                            isAnimationActive={false}
                          />
                        )}
                        <Area
                          type="monotone"
                          dataKey="equity"
                          stroke={strokeColor}
                          strokeWidth={1.75}
                          fill="url(#equityAreaFill)"
                          isAnimationActive={false}
                          activeDot={{
                            r: 4,
                            fill: "#e0a458",
                            stroke: "#19191b",
                            strokeWidth: 2,
                          }}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  ) : (
                    <div className="flex h-full items-center justify-center font-mono text-xs text-ink-muted">
                      Portfolio history will appear once valuation snapshots are recorded
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="flex flex-row items-baseline justify-between gap-4 pb-3">
                <CardTitle>Open positions</CardTitle>
                <span className="font-mono text-xs tabular-nums text-ink-muted">
                  Market value {formatCurrency(totalMarketValue)}
                </span>
              </CardHeader>
              <CardContent className="p-0">
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>Ticker</TableHead>
                      <TableHead className="text-right">Shares</TableHead>
                      <TableHead className="text-right">Avg cost</TableHead>
                      <TableHead className="text-right">Last price</TableHead>
                      <TableHead className="text-right">Weight</TableHead>
                      <TableHead className="text-right">Market value</TableHead>
                      <TableHead className="text-right">Unrealized P&amp;L</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {positions.length === 0 ? (
                      <TableRow className="hover:bg-transparent">
                        <TableCell
                          colSpan={7}
                          className="py-12 text-center font-mono text-xs text-ink-muted"
                        >
                          No open positions
                        </TableCell>
                      </TableRow>
                    ) : (
                      positions.map((pos) => {
                        const posUp = pos.unrealized_pnl >= 0;
                        const weightPct = Math.min(
                          100,
                          Math.max(0, (pos.market_value / equityBase) * 100)
                        );
                        return (
                          <TableRow key={pos.ticker}>
                            <TableCell>
                              <div className="font-mono text-[13px] font-medium text-ink-primary">
                                {pos.ticker}
                              </div>
                              {pos.company_name && (
                                <div className="mt-0.5 max-w-[180px] truncate text-xs text-ink-muted">
                                  {pos.company_name}
                                </div>
                              )}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums text-ink-secondary">
                              {pos.qty}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums text-ink-secondary">
                              {formatCurrency(pos.avg_cost)}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums text-ink-primary">
                              {formatCurrency(pos.market_price)}
                            </TableCell>
                            <TableCell className="text-right">
                              <div className="inline-flex items-center justify-end gap-2">
                                <div className="h-1 w-12 overflow-hidden rounded-full bg-white/[0.08]">
                                  <div
                                    className="h-full rounded-full bg-signal-accent"
                                    style={{ width: `${Math.min(100, weightPct * 2.5)}%` }}
                                  />
                                </div>
                                <span className="w-10 text-right font-mono text-xs tabular-nums text-ink-muted">
                                  {weightPct.toFixed(1)}%
                                </span>
                              </div>
                            </TableCell>
                            <TableCell className="text-right font-mono font-medium tabular-nums text-ink-primary">
                              {formatCurrency(pos.market_value)}
                            </TableCell>
                            <TableCell
                              className={cn(
                                "text-right font-mono tabular-nums",
                                posUp ? "text-signal-positive" : "text-signal-negative"
                              )}
                            >
                              <div className="font-medium">
                                {formatSignedCurrency(pos.unrealized_pnl)}
                              </div>
                              <div className="mt-0.5 text-xs opacity-85">
                                {formatSignedPercent(pos.unrealized_pnl_pct)}
                              </div>
                            </TableCell>
                          </TableRow>
                        );
                      })
                    )}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          </div>

          <div className="lg:col-span-4">
            <Card className="flex h-full flex-col">
              <CardHeader className="flex flex-row items-center justify-between gap-3 border-b border-white/[0.06] pb-4">
                <CardTitle>Decision log</CardTitle>
                <div
                  role="tablist"
                  aria-label="Filter decisions"
                  className="inline-flex items-center rounded-[10px] border border-white/[0.06] bg-surface-page p-1"
                >
                  {(["all", "approved", "rejected"] as DecisionFilter[]).map((key) => {
                    const active = filter === key;
                    return (
                      <button
                        key={key}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => setFilter(key)}
                        className={cn(
                          "rounded-tag px-3 py-1 text-xs transition-[color,background-color] duration-150 ease-desk focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal-accent/70",
                          active
                            ? "bg-surface-raised font-medium text-ink-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                            : "text-ink-muted hover:text-ink-secondary"
                        )}
                      >
                        {FILTER_LABELS[key]}
                      </button>
                    );
                  })}
                </div>
              </CardHeader>

              <CardContent className="desk-scroll max-h-[704px] flex-1 divide-y divide-white/[0.06] overflow-y-auto p-0">
                {filteredDecisions.length === 0 ? (
                  <div className="px-5 py-12 text-center font-mono text-xs text-ink-muted">
                    No decisions match this filter
                  </div>
                ) : (
                  filteredDecisions.map((d) => {
                    const failedChecks = Object.entries(d.guardrail_checks).filter(
                      ([, passed]) => !passed
                    );
                    const actionTone =
                      d.action === "buy"
                        ? "text-signal-positive"
                        : d.action === "sell"
                          ? "text-signal-negative"
                          : "text-ink-muted";

                    return (
                      <article
                        key={d.id}
                        className="px-5 py-4 transition-colors duration-150 ease-desk hover:bg-surface-raised/35"
                      >
                        <div className="flex items-center justify-between gap-3">
                          <div className="flex items-center gap-2 font-mono text-xs">
                            <span className="text-sm font-medium text-ink-primary">
                              {d.ticker}
                            </span>
                            <span className={cn("font-medium tabular-nums", actionTone)}>
                              {ACTION_LABELS[d.action]}
                              {d.qty > 0 ? ` ${d.qty}` : ""}
                            </span>
                            <span className="text-ink-muted" aria-hidden="true">
                              ·
                            </span>
                            <span className="inline-flex items-center gap-1.5 text-ink-secondary">
                              <span
                                className={cn(
                                  "h-1.5 w-1.5 rounded-full",
                                  d.approved ? "bg-signal-positive" : "bg-signal-negative"
                                )}
                                aria-hidden="true"
                              />
                              {d.approved ? "Approved" : "Rejected"}
                            </span>
                          </div>
                          <span className="shrink-0 font-mono text-xs tabular-nums text-ink-muted">
                            #{d.id} · {formatTimestamp(d.created_at)}
                          </span>
                        </div>

                        {d.headline && (
                          <div className="mt-2">
                            {d.url ? (
                              <a
                                href={d.url}
                                target="_blank"
                                rel="noreferrer"
                                className="group flex w-full items-start justify-between gap-2 text-sm font-normal leading-5 text-ink-primary transition-colors duration-150 ease-desk hover:text-white"
                              >
                                <span>{d.headline}</span>
                                <ArrowUpRight
                                  className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted transition-colors duration-150 ease-desk group-hover:text-signal-accent"
                                  strokeWidth={1.5}
                                />
                              </a>
                            ) : (
                              <p className="text-sm font-normal leading-5 text-ink-primary">
                                {d.headline}
                              </p>
                            )}
                          </div>
                        )}

                        {d.reasoning && (
                          <p className="mt-2 text-[13px] leading-5 text-ink-secondary">
                            {d.reasoning}
                          </p>
                        )}

                        <div className="mt-3 flex flex-wrap items-center gap-2">
                          {d.approved ? (
                            <span className="font-mono text-xs text-ink-muted">
                              {d.guardrail_checks.stop_loss
                                ? "Stop-loss exit"
                                : d.guardrail_checks.take_profit
                                  ? "Take-profit exit"
                                  : "All guardrails passed"}
                            </span>
                          ) : (
                            failedChecks.map(([name]) => (
                              <span
                                key={name}
                                className="inline-flex items-center rounded-tag border border-signal-negative/25 bg-signal-negative/[0.08] px-2 py-0.5 font-mono text-xs text-signal-negative"
                              >
                                {GUARDRAIL_LABELS[name] ?? name}
                              </span>
                            ))
                          )}
                        </div>
                      </article>
                    );
                  })
                )}
              </CardContent>
            </Card>
          </div>
        </section>

        <footer className="flex flex-wrap items-center justify-between gap-4 border-t border-white/[0.08] pt-6 font-mono text-xs text-ink-muted">
          <span>NewsFlow · Simulated paper portfolio · Excludes slippage and dividends</span>
          <span>Refreshes every 15s</span>
        </footer>
      </main>
    </div>
  );
}

export default App;
