export const API_BASE = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");

export interface PortfolioData {
  account: string;
  broker: string;
  cash: number;
  equity: number;
  pnl: number;
  pnl_pct: number;
  positions_count: number;
  kill_switch: boolean;
  ts: string | null;
}

export interface PositionItem {
  ticker: string;
  company_name: string | null;
  qty: number;
  avg_cost: number;
  market_price: number;
  market_value: number;
  unrealized_pnl: number;
  unrealized_pnl_pct: number;
  updated_at: string | null;
}

export interface DecisionItem {
  id: number;
  news_id: number | null;
  ticker: string;
  action: "buy" | "sell" | "hold";
  qty: number;
  reasoning: string | null;
  model: string | null;
  approved: boolean;
  guardrail_checks: Record<string, boolean>;
  created_at: string | null;
  headline: string | null;
  source: string | null;
  url: string | null;
  published_at: string | null;
}

export interface SnapshotPoint {
  ts: string;
  cash: number;
  equity: number;
  pnl: number;
  benchmark_equity?: number | null;
  benchmark_pnl?: number | null;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const { headers, ...rest } = init ?? {};
  const res = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: {
      "Content-Type": "application/json",
      ...(headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(res.status === 401 ? "Invalid admin key" : `Service request failed (${res.status})`);
  }
  return (await res.json()) as T;
}

export function fetchPortfolio(): Promise<PortfolioData> {
  return requestJson<PortfolioData>("/portfolio");
}

export function fetchPositions(): Promise<PositionItem[]> {
  return requestJson<PositionItem[]>("/positions");
}

export function fetchDecisions(limit = 30): Promise<DecisionItem[]> {
  return requestJson<DecisionItem[]>(`/decisions?limit=${limit}`);
}

export function fetchSnapshots(limit = 120): Promise<SnapshotPoint[]> {
  return requestJson<SnapshotPoint[]>(`/snapshots?limit=${limit}`);
}

export function verifyAdminKey(adminKey: string): Promise<{ authorized: boolean }> {
  return requestJson<{ authorized: boolean }>("/admin/verify", {
    method: "POST",
    headers: { "X-Admin-Key": adminKey },
  });
}

export function setKillSwitch(
  on: boolean,
  adminKey: string
): Promise<{ on: boolean; updated_at: string }> {
  return requestJson<{ on: boolean; updated_at: string }>("/kill-switch", {
    method: "POST",
    headers: { "X-Admin-Key": adminKey },
    body: JSON.stringify({ on }),
  });
}
