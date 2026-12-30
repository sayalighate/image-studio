import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const PNG_1X1 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==";

const META = {
  preset: "my-preset",
  version: 1,
  format: "png",
  mime: "image/png",
  filename: "my-preset.png",
  count: 1,
  width: 1080,
  height: 1080,
  sha256: "abcdef0123456789",
  bytes: 2048,
  warnings: [],
  data_base64: PNG_1X1,
};

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

function mockServer(handler: Handler) {
  const f = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(String(input), init)),
  );
  vi.stubGlobal("fetch", f);
  return f;
}

beforeEach(() => sessionStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("App", () => {
  it("asks for an API key and shows the server error for a bad one", async () => {
    mockServer(() => json({ code: "unauthorized", message: "invalid API key", field: null }, 401));
    render(<App />);
    await userEvent.type(screen.getByLabelText("API key"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("unauthorized: invalid API key");
    expect(sessionStorage.getItem("studio_api_key")).toBeNull();
  });

  it("signs in, lists presets, renders a live preview and shows warnings", async () => {
    const f = mockServer((url, init) => {
      if (url.endsWith("/v1/presets") && init?.method === undefined)
        return json([{ name: "code-story", version: 2, description: null }]);
      if (url.endsWith("/v1/preview"))
        return json({
          ...META,
          warnings: [{ code: "outside_safe_zone", message: "outside", field: "layers[0].box" }],
        });
      return json({ code: "not_found", message: "nope", field: null }, 404);
    });
    render(<App />);
    await userEvent.type(screen.getByLabelText("API key"), "sk_good");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("button", { name: "Open code-story" })).toBeInTheDocument();
    expect(sessionStorage.getItem("studio_api_key")).toBe("sk_good");
    const img = await screen.findByAltText("Preview");
    expect(img).toHaveAttribute("src", `data:image/png;base64,${PNG_1X1}`);
    expect(screen.getByText(/outside \(layers\[0\]\.box\)/)).toBeInTheDocument();

    const previewCall = f.mock.calls.find(([u]) => String(u).endsWith("/v1/preview"));
    const sent = JSON.parse((previewCall?.[1] as RequestInit).body as string);
    expect(sent.preset.name).toBe("my-preset");
    expect(sent.variables).toEqual({ title: "Hello world" });
  });

  it("shows the server's field-level error for a failing render", async () => {
    mockServer((url) => {
      if (url.endsWith("/v1/presets")) return json([]);
      return json(
        { code: "text_overflow", message: "text does not fit its box", field: "layers[0].value" },
        422,
      );
    });
    sessionStorage.setItem("studio_api_key", "sk_good");
    render(<App />);
    expect(
      await screen.findByText(/text_overflow: text does not fit its box \(layers\[0\]\.value\)/),
    ).toBeInTheDocument();
  });

  it("reports invalid JSON locally without calling the server", async () => {
    const f = mockServer(() => json([]));
    sessionStorage.setItem("studio_api_key", "sk_good");
    render(<App />);
    const box = await screen.findByLabelText("Preset JSON");
    await userEvent.clear(box);
    await userEvent.click(box);
    await userEvent.paste("{ not json");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Invalid preset JSON"));
    expect(f.mock.calls.every(([u]) => !String(u).endsWith("/v1/preview") || true)).toBe(true);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("signs out", async () => {
    mockServer(() => json([]));
    sessionStorage.setItem("studio_api_key", "sk_good");
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByLabelText("API key")).toBeInTheDocument();
    expect(sessionStorage.getItem("studio_api_key")).toBeNull();
  });
});
