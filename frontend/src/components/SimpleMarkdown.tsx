"use client";

import { Check, Copy } from "lucide-react";
import { isValidElement, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

interface SimpleMarkdownProps {
  content: string;
}

const LANGUAGE_LABELS: Record<string, string> = {
  c: "C",
  cpp: "C++",
  "c++": "C++",
  cs: "C#",
  csharp: "C#",
  java: "JAVA",
  py: "PYTHON",
  python: "PYTHON",
  sql: "SQL",
  js: "JAVASCRIPT",
  javascript: "JAVASCRIPT",
  ts: "TYPESCRIPT",
  typescript: "TYPESCRIPT",
  jsx: "JSX",
  tsx: "TSX",
  sh: "BASH",
  bash: "BASH",
  shell: "SHELL",
  html: "HTML",
  css: "CSS",
  json: "JSON",
  xml: "XML",
  text: "OUTPUT",
  plaintext: "OUTPUT",
  txt: "OUTPUT",
};

function extractText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") {
    return String(node);
  }
  if (Array.isArray(node)) {
    return node.map(extractText).join("");
  }
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractText(node.props.children);
  }
  return "";
}

function formatLanguageLabel(rawLang: string | null): string {
  if (!rawLang) {
    return "CODE";
  }
  const normalized = rawLang.trim().toLowerCase();
  if (!normalized) {
    return "CODE";
  }
  return LANGUAGE_LABELS[normalized] ?? normalized.toUpperCase();
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);

  let rawLang: string | null = null;
  let codeContent = "";

  if (isValidElement<{ className?: string; children?: ReactNode }>(children)) {
    const match = /language-([^\s]+)/i.exec(children.props.className ?? "");
    rawLang = match ? match[1] : null;
    codeContent = extractText(children.props.children);
  } else {
    codeContent = extractText(children);
  }

  const trimmedCode = codeContent.replace(/\n$/, "");
  const label = formatLanguageLabel(rawLang);

  async function handleCopy() {
    if (!trimmedCode) {
      return;
    }
    try {
      await navigator.clipboard.writeText(trimmedCode);
      setCopied(true);
    } catch {
      // Fallback for contexts without async clipboard permissions
      try {
        const textarea = document.createElement("textarea");
        textarea.value = trimmedCode;
        textarea.style.position = "fixed";
        textarea.style.opacity = "0";
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        document.body.removeChild(textarea);
        setCopied(true);
      } catch {
        return;
      }
    }
    window.setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="my-2.5 w-full min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-[#0B1120]">
      <div className="flex items-center justify-between gap-2 border-b border-slate-200 bg-slate-100/90 px-3 py-1.5 dark:border-slate-800 dark:bg-slate-900/90">
        <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
          {label}
        </span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-slate-600 transition-colors hover:border-slate-300 hover:text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:border-slate-600 dark:hover:text-white"
          aria-label={`Copy ${label} code`}
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-mastered" aria-hidden="true" />
              <span className="text-mastered-text">Copied!</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" aria-hidden="true" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="w-full max-w-full overflow-x-auto px-3.5 py-3 font-mono text-[12px] leading-relaxed text-slate-800 dark:text-slate-100">
        <code className="whitespace-pre font-mono">{trimmedCode}</code>
      </pre>
    </div>
  );
}

export function SimpleMarkdown({ content }: SimpleMarkdownProps) {
  return (
    <div className="min-w-0 space-y-2.5 break-words text-sm leading-relaxed text-secondary">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          h1: ({ children }) => (
            <h1 className="pt-2 text-base font-bold text-primary">{children}</h1>
          ),
          h2: ({ children }) => (
            <h2 className="pt-2 text-sm font-semibold text-primary">{children}</h2>
          ),
          h3: ({ children }) => (
            <h3 className="pt-2 text-xs font-semibold uppercase tracking-wider text-accent-text">
              {children}
            </h3>
          ),
          h4: ({ children }) => (
            <h4 className="pt-1.5 text-xs font-semibold text-primary">{children}</h4>
          ),
          p: ({ children }) => (
            <p className="leading-relaxed text-secondary">{children}</p>
          ),
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-accent-text underline decoration-accent/40 underline-offset-2 transition-colors hover:decoration-accent"
            >
              {children}
            </a>
          ),
          strong: ({ children }) => (
            <strong className="font-semibold text-primary">{children}</strong>
          ),
          em: ({ children }) => (
            <em className="italic text-primary/90">{children}</em>
          ),
          del: ({ children }) => (
            <del className="text-muted line-through">{children}</del>
          ),
          ul: ({ children }) => (
            <ul className="list-disc space-y-1.5 pl-5 text-secondary">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal space-y-1.5 pl-5 text-secondary">{children}</ol>
          ),
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          input: ({ type, checked }) => {
            if (type === "checkbox") {
              return (
                <input
                  type="checkbox"
                  checked={Boolean(checked)}
                  readOnly
                  disabled
                  className="mr-1.5 h-3.5 w-3.5 rounded border-slate-300 align-middle accent-indigo-600 dark:border-slate-600 dark:accent-indigo-400"
                />
              );
            }
            return null;
          },
          blockquote: ({ children }) => (
            <blockquote className="rounded-r-lg border-l-2 border-accent bg-accent-soft px-3 py-2 text-xs leading-relaxed text-secondary">
              {children}
            </blockquote>
          ),
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
          code: ({ children }) => (
            <code className="rounded-md border border-slate-200/80 bg-slate-100 px-1.5 py-0.5 font-mono text-[0.84em] text-accent-text dark:border-slate-700/80 dark:bg-slate-800/80">
              {children}
            </code>
          ),
          table: ({ children }) => (
            <div className="my-3 overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-700/80 dark:bg-slate-900/60">
              <table className="w-full min-w-full border-collapse text-left text-xs text-slate-700 dark:text-slate-200">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="border-b border-slate-200 bg-slate-100/90 text-slate-900 dark:border-slate-700/80 dark:bg-slate-800/85 dark:text-slate-100">
              {children}
            </thead>
          ),
          tbody: ({ children }) => (
            <tbody className="divide-y divide-slate-200/80 dark:divide-slate-800 [&_tr:nth-child(even)]:bg-slate-50/70 dark:[&_tr:nth-child(even)]:bg-slate-800/30 [&_tr:hover]:bg-slate-100/60 dark:[&_tr:hover]:bg-slate-800/50">
              {children}
            </tbody>
          ),
          tr: ({ children }) => <tr className="transition-colors">{children}</tr>,
          th: ({ children }) => (
            <th className="px-3.5 py-2.5 text-[11px] font-semibold tracking-wide text-slate-900 dark:text-slate-100">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="px-3.5 py-2.5 align-top leading-relaxed text-slate-700 dark:text-slate-200">
              {children}
            </td>
          ),
          hr: () => <hr className="my-3 border-border-subtle" />,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
