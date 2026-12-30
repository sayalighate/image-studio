import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Api, metaToBlob, type ImportReport } from "./api";
import { KeyGate, PreviewPane, VariablesForm, errorText } from "./components";
import { FORMATS, SIZES, type PresetSummary, type RenderMeta, type VarValues } from "./types";
import { STARTER_PRESET, parseDraft, reconcileValues, valuesForRequest } from "./vars";

const KEY_STORE = "studio_api_key";
const PREVIEW_DELAY_MS = 500;

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function App() {
  const [key, setKey] = useState<string | null>(() => sessionStorage.getItem(KEY_STORE));
  const [gateError, setGateError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const api = useMemo(() => (key ? new Api(key) : null), [key]);

  const signOut = useCallback(() => {
    sessionStorage.removeItem(KEY_STORE);
    setKey(null);
  }, []);

  const signIn = async (candidate: string) => {
    setChecking(true);
    setGateError(null);
    try {
      await new Api(candidate).listPresets();
      sessionStorage.setItem(KEY_STORE, candidate);
      setKey(candidate);
    } catch (e) {
      setGateError(errorText(e));
    } finally {
      setChecking(false);
    }
  };

  if (!api) return <KeyGate onSubmit={signIn} error={gateError} busy={checking} />;
  return <Studio api={api} onSignOut={signOut} />;
}

function Studio({ api, onSignOut }: { api: Api; onSignOut: () => void }) {
  const [presets, setPresets] = useState<PresetSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [text, setText] = useState(() => JSON.stringify(STARTER_PRESET, null, 2));
  const [values, setValues] = useState<VarValues>({});
  const [size, setSize] = useState<string>("");
  const [format, setFormat] = useState<string>("png");
  const [meta, setMeta] = useState<RenderMeta | null>(null);
  const [rendering, setRendering] = useState(false);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [report, setReport] = useState<ImportReport | null>(null);
  const importRef = useRef<HTMLInputElement>(null);

  const draft = useMemo(() => parseDraft(text), [text]);
  const variables = draft.ok ? draft.preset.variables : undefined;

  const refresh = useCallback(async () => {
    try {
      setPresets(await api.listPresets());
    } catch (e) {
      setActionError(errorText(e));
    }
  }, [api]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // keep variable values in step with the declared variables
  useEffect(() => {
    setValues((cur) => reconcileValues(variables, cur));
  }, [variables]);

  // debounced live preview
  useEffect(() => {
    if (!draft.ok) {
      setRenderError(`Invalid preset JSON: ${draft.error}`);
      return;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      setRendering(true);
      try {
        const res = await api.preview(
          draft.preset,
          { variables: valuesForRequest(variables, values), size: size || null, format: "png" },
          ctrl.signal,
        );
        setMeta(res);
        setRenderError(null);
      } catch (e) {
        if (!ctrl.signal.aborted) {
          setRenderError(errorText(e));
          setMeta(null);
        }
      } finally {
        if (!ctrl.signal.aborted) setRendering(false);
      }
    }, PREVIEW_DELAY_MS);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [api, draft, variables, values, size]);

  const run = async (label: string, fn: () => Promise<string | void>) => {
    setActionError(null);
    setNotice(null);
    try {
      setNotice((await fn()) || label);
    } catch (e) {
      setActionError(errorText(e));
    }
  };

  const open = (name: string) =>
    run(`Opened ${name}`, async () => {
      const def = await api.getPreset(name);
      setText(JSON.stringify(def, null, 2));
      setSelected(name);
      setSize("");
      setReport(null);
      setValues({});
    });

  const newPreset = () => {
    setText(JSON.stringify(STARTER_PRESET, null, 2));
    setSelected(null);
    setValues({});
    setReport(null);
    setNotice("New preset");
  };

  const save = () =>
    run("Saved", async () => {
      if (!draft.ok) throw new Error(draft.error);
      const name = draft.preset.name;
      const saved =
        selected && selected === name
          ? await api.updatePreset(name, draft.preset)
          : await api.createPreset(draft.preset);
      setSelected(saved.name);
      setText(JSON.stringify(saved, null, 2));
      await refresh();
      return `Saved ${saved.name} (v${saved.version ?? 1})`;
    });

  const duplicate = () =>
    run("Duplicated", async () => {
      if (!selected) throw new Error("Save the preset first");
      const newName = window.prompt("Name for the copy", `${selected}-copy`);
      if (!newName) return;
      const copy = await api.duplicatePreset(selected, newName);
      await refresh();
      setSelected(copy.name);
      setText(JSON.stringify(copy, null, 2));
    });

  const remove = () =>
    run("Deleted", async () => {
      if (!selected) throw new Error("Nothing selected");
      if (!window.confirm(`Delete preset "${selected}" and all its versions?`)) return;
      await api.deletePreset(selected);
      setSelected(null);
      await refresh();
    });

  const exportPreset = (fmt: "json" | "yaml") =>
    run("Exported", async () => {
      if (!selected) throw new Error("Save the preset first");
      saveBlob(await api.exportPreset(selected, fmt), `${selected}.${fmt}`);
    });

  const importFile = (file: File | undefined) =>
    run("Imported", async () => {
      if (!file) return;
      const res = await api.importFile(file, true);
      setReport(res.report);
      await refresh();
      setSelected(res.preset.name);
      setText(JSON.stringify(res.preset, null, 2));
      setValues({});
      return `Imported ${res.preset.name}`;
    });

  const download = () =>
    run("Downloaded", async () => {
      if (!draft.ok) throw new Error(draft.error);
      const res = await api.preview(draft.preset, {
        variables: valuesForRequest(variables, values),
        size: size || null,
        format,
        guides: false,
      });
      saveBlob(metaToBlob(res), res.filename);
    });

  const canvas = draft.ok ? draft.preset.canvas : null;

  return (
    <div className="app">
      <header>
        <h1>Image Studio</h1>
        <span className="muted">
          {selected ? `${selected}` : "unsaved preset"}
          {canvas ? ` · ${canvas.width}×${canvas.height}` : ""}
        </span>
        <span className="spacer" />
        <button onClick={onSignOut}>Sign out</button>
      </header>

      <aside aria-label="Presets">
        <div className="row">
          <button onClick={newPreset}>New</button>
          <button onClick={() => importRef.current?.click()}>Import</button>
          <input
            ref={importRef}
            type="file"
            hidden
            aria-label="Import file"
            accept=".json,.yaml,.yml,.psd,.svg,.xmp,.cube"
            onChange={(e) => {
              void importFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </div>
        <ul className="presets">
          {presets.map((p) => (
            <li key={p.name}>
              <button
                className={p.name === selected ? "active" : ""}
                onClick={() => void open(p.name)}
                aria-label={`Open ${p.name}`}
              >
                {p.name} <span className="muted">v{p.version}</span>
              </button>
            </li>
          ))}
          {presets.length === 0 && <li className="muted">No presets yet.</li>}
        </ul>
      </aside>

      <main>
        <div className="toolbar">
          <label>
            Size{" "}
            <select aria-label="Size" value={size} onChange={(e) => setSize(e.target.value)}>
              <option value="">canvas default</option>
              {SIZES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label>
            Format{" "}
            <select aria-label="Format" value={format} onChange={(e) => setFormat(e.target.value)}>
              {FORMATS.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
          </label>
          <button onClick={() => void download()} disabled={!draft.ok}>
            Download
          </button>
          <span className="spacer" />
          <button className="primary" onClick={() => void save()} disabled={!draft.ok}>
            Save
          </button>
          <button onClick={() => void duplicate()} disabled={!selected}>
            Duplicate
          </button>
          <button onClick={() => void exportPreset("json")} disabled={!selected}>
            Export JSON
          </button>
          <button onClick={() => void exportPreset("yaml")} disabled={!selected}>
            Export YAML
          </button>
          <button className="danger" onClick={() => void remove()} disabled={!selected}>
            Delete
          </button>
        </div>
        {notice && (
          <p role="status" className="notice">
            {notice}
          </p>
        )}
        {actionError && (
          <p role="alert" className="error">
            {actionError}
          </p>
        )}
        {report && (
          <details open className="report">
            <summary>
              Import report: {report.converted} converted, {report.unsupported.length} unsupported
            </summary>
            <ul>
              {report.unsupported.map((u) => (
                <li key={u}>{u}</li>
              ))}
            </ul>
          </details>
        )}
        <PreviewPane meta={meta} loading={rendering} error={renderError} />
      </main>

      <aside aria-label="Editor" className="editor">
        <h2>Variables</h2>
        <VariablesForm
          api={api}
          variables={variables}
          values={values}
          onChange={(n, v) => setValues((cur) => ({ ...cur, [n]: v }))}
        />
        <h2>Preset JSON</h2>
        <label htmlFor="preset-json" className="sr-only">
          Preset JSON
        </label>
        <textarea
          id="preset-json"
          spellCheck={false}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        {!draft.ok && <p className="error">{draft.error}</p>}
      </aside>
    </div>
  );
}
