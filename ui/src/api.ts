import type { PresetDef, PresetSummary, RenderMeta, VarValues } from "./types";

/** Error body from the server: {code, message, field}. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly field: string | null;

  constructor(status: number, code: string, message: string, field: string | null) {
    super(message);
    this.status = status;
    this.code = code;
    this.field = field;
  }
}

/**
 * The UI is served at <prefix>/ui/. API calls go to <prefix>, so the app works behind a
 * reverse proxy path such as /studio without configuration.
 */
export function apiBase(pathname: string = window.location.pathname): string {
  const i = pathname.indexOf("/ui/");
  if (i >= 0) return pathname.slice(0, i);
  return pathname.endsWith("/ui") ? pathname.slice(0, -3) : "";
}

export interface RenderOptions {
  variables: VarValues;
  format?: string;
  size?: string | null;
  quality?: number;
  guides?: boolean;
}

export class Api {
  constructor(
    private readonly key: string,
    private readonly base: string = apiBase(),
    private readonly fetchImpl: typeof fetch = (...args) => fetch(...args),
  ) {}

  private async call(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${this.key}`);
    const res = await this.fetchImpl(`${this.base}${path}`, { ...init, headers });
    if (!res.ok) throw await toError(res);
    return res;
  }

  private json(method: string, path: string, body?: unknown, signal?: AbortSignal) {
    return this.call(path, {
      method,
      signal,
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  }

  async listPresets(): Promise<PresetSummary[]> {
    return (await this.call("/v1/presets")).json();
  }

  async getPreset(name: string): Promise<PresetDef> {
    return (await this.call(`/v1/presets/${encodeURIComponent(name)}`)).json();
  }

  async createPreset(def: PresetDef): Promise<PresetDef> {
    return (await this.json("POST", "/v1/presets", def)).json();
  }

  async updatePreset(name: string, def: PresetDef): Promise<PresetDef> {
    return (await this.json("PUT", `/v1/presets/${encodeURIComponent(name)}`, def)).json();
  }

  async deletePreset(name: string): Promise<void> {
    await this.call(`/v1/presets/${encodeURIComponent(name)}`, { method: "DELETE" });
  }

  async duplicatePreset(name: string, newName: string): Promise<PresetDef> {
    const res = await this.json("POST", `/v1/presets/${encodeURIComponent(name)}/duplicate`, {
      name: newName,
    });
    return res.json();
  }

  async importFile(
    file: File,
    replace = false,
  ): Promise<{ preset: PresetDef; report: ImportReport }> {
    const form = new FormData();
    form.append("file", file);
    form.append("replace", String(replace));
    return (await this.call("/v1/presets/import", { method: "POST", body: form })).json();
  }

  async exportPreset(name: string, format: "json" | "yaml"): Promise<Blob> {
    const res = await this.call(`/v1/presets/${encodeURIComponent(name)}/export?format=${format}`);
    return res.blob();
  }

  /** Render an unsaved or edited preset. JSON response carries the image as base64. */
  async preview(preset: PresetDef, opts: RenderOptions, signal?: AbortSignal): Promise<RenderMeta> {
    const body = {
      preset,
      variables: opts.variables,
      format: opts.format ?? "png",
      size: opts.size ?? null,
      quality: opts.quality ?? 90,
      guides: opts.guides ?? true,
      response: "json",
    };
    return (await this.json("POST", "/v1/preview", body, signal)).json();
  }

  async listFonts(): Promise<{ family: string; bundled: boolean }[]> {
    return (await this.call("/v1/fonts")).json();
  }

  async uploadFont(file: File): Promise<{ family: string }> {
    const form = new FormData();
    form.append("file", file);
    return (await this.call("/v1/fonts", { method: "POST", body: form })).json();
  }

  async uploadAsset(file: File): Promise<{ id: string; filename: string }> {
    const form = new FormData();
    form.append("file", file);
    return (await this.call("/v1/assets", { method: "POST", body: form })).json();
  }
}

export interface ImportReport {
  converted: number;
  unsupported: string[];
}

async function toError(res: Response): Promise<ApiError> {
  try {
    const b = (await res.json()) as { code?: string; message?: string; field?: string | null };
    return new ApiError(
      res.status,
      b.code ?? "error",
      b.message ?? res.statusText,
      b.field ?? null,
    );
  } catch {
    return new ApiError(res.status, "error", res.statusText || `HTTP ${res.status}`, null);
  }
}

export function metaToBlob(meta: RenderMeta): Blob {
  const bin = atob(meta.data_base64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: meta.mime });
}
