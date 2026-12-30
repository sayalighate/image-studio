import { describe, expect, it } from "vitest";
import { STARTER_PRESET, defaultFor, parseDraft, reconcileValues, valuesForRequest } from "./vars";

describe("parseDraft", () => {
  it("accepts the starter preset", () => {
    expect(parseDraft(JSON.stringify(STARTER_PRESET)).ok).toBe(true);
  });
  it.each([
    ["{", "JSON"],
    ["[]", "object"],
    ["{}", "name is required"],
    ['{"name":"a"}', "canvas is required"],
    ['{"name":"a","canvas":{}}', "layers must be a list"],
  ])("rejects %s", (text, fragment) => {
    const r = parseDraft(text);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toContain(fragment);
  });
});

describe("variables", () => {
  it("picks sensible defaults per type", () => {
    expect(defaultFor({ type: "string" })).toBe("");
    expect(defaultFor({ type: "number", min: 3 })).toBe(3);
    expect(defaultFor({ type: "bool" })).toBe(false);
    expect(defaultFor({ type: "color" })).toBe("#ffffff");
    expect(defaultFor({ type: "string", default: "hi" })).toBe("hi");
  });

  it("keeps existing values, adds new ones and drops removed ones", () => {
    const out = reconcileValues(
      { a: { type: "string" }, b: { type: "number", default: 5 } },
      { a: "kept", gone: "x" },
    );
    expect(out).toEqual({ a: "kept", b: 5 });
  });

  it("omits empty optional values but keeps empty required ones", () => {
    const vars = {
      opt: { type: "string" as const },
      req: { type: "string" as const, required: true },
    };
    expect(valuesForRequest(vars, { opt: "", req: "" })).toEqual({ req: "" });
    expect(valuesForRequest(vars, { opt: "x", req: "y" })).toEqual({ opt: "x", req: "y" });
  });
});
