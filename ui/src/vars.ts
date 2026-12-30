import type { PresetDef, VarSpec, VarValues } from "./types";

export type ParsedDraft = { ok: true; preset: PresetDef } | { ok: false; error: string };

/** Parse the JSON text of the editor. Only checks the shape; the server validates the rest. */
export function parseDraft(text: string): ParsedDraft {
  let obj: unknown;
  try {
    obj = JSON.parse(text);
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : "invalid JSON" };
  }
  if (typeof obj !== "object" || obj === null || Array.isArray(obj)) {
    return { ok: false, error: "preset must be a JSON object" };
  }
  const p = obj as Partial<PresetDef>;
  if (typeof p.name !== "string" || !p.name) return { ok: false, error: "name is required" };
  if (!p.canvas || typeof p.canvas !== "object") return { ok: false, error: "canvas is required" };
  if (!Array.isArray(p.layers)) return { ok: false, error: "layers must be a list" };
  return { ok: true, preset: obj as PresetDef };
}

export function defaultFor(spec: VarSpec): string | number | boolean {
  if (spec.default !== undefined && spec.default !== null) return spec.default;
  switch (spec.type ?? "string") {
    case "number":
      return spec.min ?? 0;
    case "bool":
      return false;
    case "color":
      return "#ffffff";
    default:
      return "";
  }
}

/** Keep values for variables that still exist, add defaults for new ones. */
export function reconcileValues(
  variables: Record<string, VarSpec> | undefined,
  current: VarValues,
): VarValues {
  const out: VarValues = {};
  for (const [name, spec] of Object.entries(variables ?? {})) {
    out[name] = name in current ? current[name] : defaultFor(spec);
  }
  return out;
}

/** Drop empty optional values so the server applies its own defaults. */
export function valuesForRequest(
  variables: Record<string, VarSpec> | undefined,
  values: VarValues,
): VarValues {
  const out: VarValues = {};
  for (const [name, spec] of Object.entries(variables ?? {})) {
    const v = values[name];
    if (v === undefined) continue;
    if (v === "" && !spec.required) continue;
    out[name] = v;
  }
  return out;
}

export const STARTER_PRESET: PresetDef = {
  name: "my-preset",
  description: "Title on a gradient",
  canvas: {
    width: 1080,
    height: 1080,
    background: {
      kind: "linear",
      angle: 135,
      stops: [
        { color: "#0f172a", at: 0 },
        { color: "#1e3a8a", at: 1 },
      ],
    },
  },
  variables: { title: { type: "string", required: true, max: 80, default: "Hello world" } },
  layers: [
    {
      type: "text",
      value: "{{title}}",
      box: [80, 300, 920, 480],
      font: "Inter",
      size: [40, 120],
      weight: 800,
      color: "#ffffff",
      align: "center",
      valign: "middle",
    },
  ],
};
