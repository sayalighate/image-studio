export type VarType = "string" | "number" | "bool" | "image" | "color";

export interface VarSpec {
  type?: VarType;
  required?: boolean;
  default?: string | number | boolean | null;
  max?: number | null;
  min?: number | null;
  enum?: (string | number)[] | null;
  description?: string | null;
}

export interface PresetDef {
  name: string;
  version?: number;
  description?: string | null;
  canvas: { width: number; height: number; background?: unknown };
  variables?: Record<string, VarSpec>;
  layers: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface PresetSummary {
  name: string;
  version: number;
  description: string | null;
}

export interface RenderMeta {
  preset: string;
  version: number;
  format: string;
  mime: string;
  filename: string;
  count: number;
  width: number;
  height: number;
  sha256: string;
  bytes: number;
  warnings: { code: string; message: string; field: string | null }[];
  data_base64: string;
}

export type VarValues = Record<string, string | number | boolean>;

export const SIZES = ["1080x1080", "1080x1350", "1080x1920", "1600x900"] as const;
export const FORMATS = ["png", "jpeg", "webp", "pdf", "zip"] as const;
