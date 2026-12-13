"use client";

import { FormEvent, useState } from "react";
import {
  getWorkspaceGraph,
  ingestSyllabus,
  type WorkspaceGraphResponse,
  type WorkspaceIngestResponse,
} from "@/lib/api";

export default function HomePage() {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ingestResult, setIngestResult] = useState<WorkspaceIngestResponse | null>(null);
  const [graph, setGraph] = useState<WorkspaceGraphResponse | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedFile) {
      setError("Please select a PDF syllabus file to upload.");
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const created = await ingestSyllabus({
        file: selectedFile,
        title: title.trim() || undefined,
      });
      setIngestResult(created);
      const loadedGraph = await getWorkspaceGraph(created.workspace_id);
      setGraph(loadedGraph);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to ingest syllabus.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-4xl flex-col gap-8 px-6 py-12">
      <header className="space-y-2 border-b border-zinc-800 pb-6">
        <h1 className="text-2xl font-semibold tracking-tight text-zinc-100">
          Adaptive Concept-Graph Engine
        </h1>
        <p className="text-sm text-zinc-400">
          Upload a course syllabus PDF to extract a verified prerequisite DAG stored in PostgreSQL.
        </p>
      </header>

      <section className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-6">
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="workspace-title" className="block text-sm font-medium text-zinc-200">
              Workspace Title (optional)
            </label>
            <input
              id="workspace-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Derived from syllabus if left blank"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder-zinc-500 focus:border-zinc-500 focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="syllabus-pdf" className="block text-sm font-medium text-zinc-200">
              Syllabus PDF
            </label>
            <input
              id="syllabus-pdf"
              type="file"
              accept="application/pdf,.pdf"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
              className="block w-full text-sm text-zinc-300 file:mr-4 file:rounded-lg file:border-0 file:bg-zinc-800 file:px-4 file:py-2 file:text-sm file:font-medium file:text-zinc-100 hover:file:bg-zinc-700"
            />
          </div>

          {error && (
            <p role="alert" className="rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={loading}
            className="rounded-lg bg-zinc-100 px-4 py-2 text-sm font-medium text-zinc-950 transition hover:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {loading ? "Extracting Concept Graph..." : "Ingest Syllabus"}
          </button>
        </form>
      </section>

      {ingestResult && graph && (
        <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-6">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 pb-4">
            <div>
              <h2 className="text-lg font-medium text-zinc-100">{graph.title}</h2>
              <p className="text-xs text-zinc-400">
                Workspace ID: <code className="text-zinc-300">{graph.workspace_id}</code>
              </p>
            </div>
            <div className="flex gap-4 text-xs text-zinc-300">
              <span>{graph.nodes.length} concepts</span>
              <span>{graph.edges.length} prerequisite edges</span>
              <span>{ingestResult.dropped_edges.length} cyclic edges pruned</span>
            </div>
          </div>

          <div className="space-y-2">
            <h3 className="text-sm font-medium text-zinc-300">Topological Learning Order</h3>
            <ol className="list-inside list-decimal space-y-1 text-sm text-zinc-400">
              {graph.topological_order.map((key) => {
                const node = graph.nodes.find((n) => n.concept_key === key);
                return (
                  <li key={key}>
                    <span className="font-medium text-zinc-200">{node?.name ?? key}</span>{" "}
                    <code className="text-xs text-zinc-500">({key})</code>
                  </li>
                );
              })}
            </ol>
          </div>
        </section>
      )}
    </main>
  );
}
