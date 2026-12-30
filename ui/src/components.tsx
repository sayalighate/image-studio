import { useState, type FormEvent } from "react";
import { ApiError, type Api } from "./api";
import type { RenderMeta, VarSpec, VarValues } from "./types";

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    return `${e.code}: ${e.message}${e.field ? ` (${e.field})` : ""}`;
  }
  return e instanceof Error ? e.message : String(e);
}

export function KeyGate({
  onSubmit,
  error,
  busy,
}: {
  onSubmit: (key: string) => void;
  error: string | null;
  busy: boolean;
}) {
  const [key, setKey] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (key.trim()) onSubmit(key.trim());
  };
  return (
    <main className="gate">
      <form onSubmit={submit} className="card">
        <h1>Image Studio</h1>
        <p className="muted">Enter an API key. It stays in this browser tab (session storage).</p>
        <label htmlFor="api-key">API key</label>
        <input
          id="api-key"
          type="password"
          autoComplete="off"
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
        <button type="submit" disabled={busy || !key.trim()}>
          {busy ? "Checking…" : "Sign in"}
        </button>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
      </form>
    </main>
  );
}

export function VariablesForm({
  api,
  variables,
  values,
  onChange,
}: {
  api: Api;
  variables: Record<string, VarSpec> | undefined;
  values: VarValues;
  onChange: (name: string, value: string | number | boolean) => void;
}) {
  const entries = Object.entries(variables ?? {});
  const [uploadError, setUploadError] = useState<string | null>(null);
  if (entries.length === 0) return <p className="muted">This preset has no variables.</p>;

  const upload = async (name: string, file: File | undefined) => {
    if (!file) return;
    try {
      setUploadError(null);
      const asset = await api.uploadAsset(file);
      onChange(name, asset.id);
    } catch (e) {
      setUploadError(errorText(e));
    }
  };

  return (
    <div className="vars">
      {entries.map(([name, spec]) => {
        const type = spec.type ?? "string";
        const id = `var-${name}`;
        const value = values[name];
        const label = (
          <label htmlFor={id}>
            {name}
            {spec.required ? " *" : ""}
            {spec.description ? <span className="muted"> {spec.description}</span> : null}
          </label>
        );
        if (type === "bool") {
          return (
            <div key={name} className="field row">
              <input
                id={id}
                type="checkbox"
                checked={value === true}
                onChange={(e) => onChange(name, e.target.checked)}
              />
              {label}
            </div>
          );
        }
        if (spec.enum && spec.enum.length > 0) {
          return (
            <div key={name} className="field">
              {label}
              <select
                id={id}
                value={String(value)}
                onChange={(e) => onChange(name, e.target.value)}
              >
                {spec.enum.map((o) => (
                  <option key={String(o)} value={String(o)}>
                    {String(o)}
                  </option>
                ))}
              </select>
            </div>
          );
        }
        if (type === "number") {
          return (
            <div key={name} className="field">
              {label}
              <input
                id={id}
                type="number"
                value={value === undefined ? "" : Number(value)}
                min={spec.min ?? undefined}
                max={spec.max ?? undefined}
                onChange={(e) => onChange(name, e.target.value === "" ? 0 : Number(e.target.value))}
              />
            </div>
          );
        }
        if (type === "color") {
          return (
            <div key={name} className="field">
              {label}
              <input
                id={id}
                type="color"
                value={String(value ?? "#ffffff")}
                onChange={(e) => onChange(name, e.target.value)}
              />
            </div>
          );
        }
        if (type === "image") {
          return (
            <div key={name} className="field">
              {label}
              <input
                id={id}
                type="text"
                placeholder="asset id, data URI or allowed https URL"
                value={String(value ?? "")}
                onChange={(e) => onChange(name, e.target.value)}
              />
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/svg+xml"
                aria-label={`Upload image for ${name}`}
                onChange={(e) => void upload(name, e.target.files?.[0])}
              />
              {uploadError && <p className="error">{uploadError}</p>}
            </div>
          );
        }
        const long = spec.max === undefined || spec.max === null || spec.max > 120;
        return (
          <div key={name} className="field">
            {label}
            {long ? (
              <textarea
                id={id}
                rows={5}
                value={String(value ?? "")}
                onChange={(e) => onChange(name, e.target.value)}
              />
            ) : (
              <input
                id={id}
                type="text"
                maxLength={spec.max ?? undefined}
                value={String(value ?? "")}
                onChange={(e) => onChange(name, e.target.value)}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

export function PreviewPane({
  meta,
  loading,
  error,
}: {
  meta: RenderMeta | null;
  loading: boolean;
  error: string | null;
}) {
  const isImage = meta?.mime.startsWith("image/") ?? false;
  return (
    <section className="preview" aria-label="Preview">
      {loading && <span className="badge">Rendering…</span>}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {meta && isImage && (
        <img alt="Preview" src={`data:${meta.mime};base64,${meta.data_base64}`} />
      )}
      {meta && !isImage && (
        <p className="muted">
          This preset renders {meta.count} images (carousel). Use Download to get the ZIP.
        </p>
      )}
      {meta && (
        <ul className="meta">
          <li>
            {meta.width}×{meta.height}
          </li>
          <li>{(meta.bytes / 1024).toFixed(0)} KB</li>
          {meta.count > 1 && <li>{meta.count} images</li>}
          <li title={meta.sha256}>sha {meta.sha256.slice(0, 8)}</li>
          {meta.warnings.map((w) => (
            <li key={`${w.code}${w.field}`} className="warn">
              {w.message} ({w.field})
            </li>
          ))}
        </ul>
      )}
      {!meta && !loading && !error && <p className="muted">Nothing to preview yet.</p>}
    </section>
  );
}
