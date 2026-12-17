import { apiRequest, getStoredAccessToken } from "../../shared/api/client";
import type {
  AnalogSearchRequest,
  AnalogSearchResponse,
  ClassicScenarioPublic,
  CoachExplainAnalogRequest,
  CoachExplainResponse,
  DrillRevealRequest,
  DrillStartRequest,
  DrillViewResponse,
  ReviewNoteCreateRequest,
  ReviewNoteRecord,
  ReviewNoteUpdateRequest,
  ScopeCatalogResponse,
  TimeMachineStatsResponse,
} from "./types";

export function parseTimeMachineError(err: unknown): { code?: string; message: string } {
  const raw = err instanceof Error ? err.message : String(err || "请求失败");
  const jsonStart = raw.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(raw.slice(jsonStart)) as {
        detail?: string | { code?: string; message?: string };
      };
      if (typeof parsed.detail === "string") {
        return { message: parsed.detail };
      }
      if (parsed.detail && typeof parsed.detail === "object") {
        return {
          code: parsed.detail.code,
          message: parsed.detail.message || raw,
        };
      }
    } catch {
      // fall through to raw error message
    }
  }
  return { message: raw };
}

export function searchAnalogs(req: AnalogSearchRequest): Promise<AnalogSearchResponse> {
  return apiRequest<AnalogSearchResponse>("/api/timemachine/analog/search", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function fetchAnalogScopes(): Promise<ScopeCatalogResponse> {
  return apiRequest<ScopeCatalogResponse>("/api/timemachine/analog/scopes");
}

export function explainAnalog(req: CoachExplainAnalogRequest): Promise<CoachExplainResponse> {
  return apiRequest<CoachExplainResponse>("/api/timemachine/analog/explain", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function fetchClassicScenarios(): Promise<{ items: ClassicScenarioPublic[] }> {
  return apiRequest<{ items: ClassicScenarioPublic[] }>("/api/timemachine/drills/scenarios");
}

export function startDrill(req: DrillStartRequest): Promise<DrillViewResponse> {
  return apiRequest<DrillViewResponse>("/api/timemachine/drills/start", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function revealDrill(drillId: string, req: DrillRevealRequest): Promise<DrillViewResponse> {
  return apiRequest<DrillViewResponse>(
    `/api/timemachine/drills/${encodeURIComponent(drillId)}/reveal`,
    {
      method: "POST",
      body: JSON.stringify(req),
    }
  );
}

export function explainDrill(drillId: string, agentId: string): Promise<CoachExplainResponse> {
  return apiRequest<CoachExplainResponse>(
    `/api/timemachine/drills/${encodeURIComponent(drillId)}/explain`,
    {
      method: "POST",
      body: JSON.stringify({ agent_id: agentId }),
    }
  );
}

export function listReviewNotes(params: {
  note_type?: string;
  tag?: string;
  result?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<{ total: number; items: ReviewNoteRecord[] }> {
  const qs = new URLSearchParams();
  if (params.note_type) qs.set("note_type", params.note_type);
  if (params.tag) qs.set("tag", params.tag);
  if (params.result) qs.set("result", params.result);
  if (params.search) qs.set("search", params.search);
  if (params.limit) qs.set("limit", String(params.limit));
  if (params.offset) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiRequest<{ total: number; items: ReviewNoteRecord[] }>(`/api/timemachine/notes${suffix}`);
}

export function createReviewNote(req: ReviewNoteCreateRequest): Promise<ReviewNoteRecord> {
  return apiRequest<ReviewNoteRecord>("/api/timemachine/notes", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function updateReviewNote(
  noteId: string,
  req: ReviewNoteUpdateRequest
): Promise<ReviewNoteRecord> {
  return apiRequest<ReviewNoteRecord>(`/api/timemachine/notes/${encodeURIComponent(noteId)}`, {
    method: "PUT",
    body: JSON.stringify(req),
  });
}

export function deleteReviewNote(noteId: string): Promise<{ deleted: boolean; note_id: string }> {
  return apiRequest<{ deleted: boolean; note_id: string }>(
    `/api/timemachine/notes/${encodeURIComponent(noteId)}`,
    { method: "DELETE" }
  );
}

export function fetchTimeMachineStats(blindOnly = true): Promise<TimeMachineStatsResponse> {
  return apiRequest<TimeMachineStatsResponse>(
    `/api/timemachine/stats?blind_only=${blindOnly ? "true" : "false"}`
  );
}

export async function exportReviewNotesMarkdown(params: {
  note_id?: string;
  note_type?: string;
  tag?: string;
  result?: string;
  search?: string;
}): Promise<string> {
  const qs = new URLSearchParams();
  if (params.note_id) qs.set("note_id", params.note_id);
  if (params.note_type) qs.set("note_type", params.note_type);
  if (params.tag) qs.set("tag", params.tag);
  if (params.result) qs.set("result", params.result);
  if (params.search) qs.set("search", params.search);
  const headers: Record<string, string> = {};
  const tok = getStoredAccessToken();
  if (tok) headers["X-Access-Token"] = tok;

  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(`/api/timemachine/notes/export${suffix}`, { headers });
  if (!res.ok) {
    throw new Error(`导出失败 (${res.status})`);
  }
  return await res.text();
}
