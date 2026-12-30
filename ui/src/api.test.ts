import { describe, expect, it, vi } from "vitest";
import { Api, ApiError, apiBase, metaToBlob } from "./api";
import type { PresetDef, RenderMeta } from "./types";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const PRESET: PresetDef = {
  name: "p",
  canvas: { width: 1080, height: 1080 },
  layers: [{ type: "shape", box: [0, 0, 10, 10] }],
};

describe("apiBase", () => {
  it("is empty when served at /ui/", () => expect(apiBase("/ui/")).toBe(""));
  it("keeps a reverse proxy prefix", () => expect(apiBase("/studio/ui/")).toBe("/studio"));
  it("ignores the file part", () => expect(apiBase("/studio/ui/index.html")).toBe("/studio"));
  it("handles /ui without slash", () => expect(apiBase("/studio/ui")).toBe("/studio"));
  it("falls back to the origin root", () => expect(apiBase("/")).toBe(""));
});

describe("Api", () => {
  it("sends the key as a Bearer token and parses lists", async () => {
    const f = vi.fn().mockResolvedValue(json([{ name: "a", version: 1, description: null }]));
    const list = await new Api("sk_test", "/studio", f).listPresets();
    expect(list[0].name).toBe("a");
    const [url, init] = f.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/studio/v1/presets");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer sk_test");
  });

  it("turns server errors into ApiError with code, message and field", async () => {
    const f = vi.fn().mockResolvedValue(
      json(
        {
          code: "validation_error",
          message: "missing required variable",
          field: "variables.title",
        },
        422,
      ),
    );
    const err = await new Api("k", "", f).preview(PRESET, { variables: {} }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({
      status: 422,
      code: "validation_error",
      field: "variables.title",
      message: "missing required variable",
    });
  });

  it("copes with non-JSON error bodies", async () => {
    const f = vi
      .fn()
      .mockResolvedValue(new Response("Bad gateway", { status: 502, statusText: "Bad Gateway" }));
    const err = await new Api("k", "", f).listPresets().catch((e) => e);
    expect(err).toMatchObject({ status: 502, code: "error", message: "Bad Gateway" });
  });

  it("posts previews as JSON with the json response mode", async () => {
    const f = vi.fn().mockResolvedValue(json({ ok: true }));
    await new Api("k", "", f).preview(PRESET, { variables: { title: "x" }, size: "1600x900" });
    const [url, init] = f.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/v1/preview");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toMatchObject({
      preset: PRESET,
      variables: { title: "x" },
      size: "1600x900",
      response: "json",
      format: "png",
    });
  });

  it("uses PUT for updates and encodes names", async () => {
    const f = vi.fn().mockResolvedValue(json(PRESET));
    await new Api("k", "", f).updatePreset("a b", PRESET);
    const [url, init] = f.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/v1/presets/a%20b");
    expect(init.method).toBe("PUT");
  });

  it("uploads files as multipart without a JSON content type", async () => {
    const f = vi.fn().mockResolvedValue(json({ id: "a".repeat(24), filename: "x.png" }));
    await new Api("k", "", f).uploadAsset(new File(["x"], "x.png", { type: "image/png" }));
    const [, init] = f.mock.calls[0] as [string, RequestInit];
    expect(init.body).toBeInstanceOf(FormData);
    expect(new Headers(init.headers).has("Content-Type")).toBe(false);
  });
});

describe("metaToBlob", () => {
  it("decodes base64 into a blob with the right type", async () => {
    const meta = { mime: "image/png", data_base64: btoa("PNG!") } as RenderMeta;
    const blob = metaToBlob(meta);
    expect(blob.type).toBe("image/png");
    expect(blob.size).toBe(4);
  });
});
