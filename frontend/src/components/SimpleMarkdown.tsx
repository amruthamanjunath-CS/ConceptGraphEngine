"use client";

import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkMath from "remark-math";

interface SimpleMarkdownProps {
  content: string;
}

export function SimpleMarkdown({ content }: SimpleMarkdownProps) {
  return (
    <div className="space-y-2.5 text-sm leading-relaxed text-zinc-300">
      <ReactMarkdown
        remarkPlugins={[remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          h1: ({ children }) => (
            <h1 className="pt-2 text-base font-bold text-zinc-100">{children}</h1>
          ),
          h2: ({ children }) => (
            <h2 className="pt-2 text-sm font-semibold text-zinc-100">{children}</h2>
          ),
          h3: ({ children }) => (
            <h3 className="pt-2 text-xs font-semibold uppercase tracking-wider text-sky-300">
              {children}
            </h3>
          ),
          h4: ({ children }) => (
            <h4 className="pt-1.5 text-xs font-semibold text-zinc-200">{children}</h4>
          ),
          p: ({ children }) => (
            <p className="leading-relaxed text-zinc-300">{children}</p>
          ),
          strong: ({ children }) => (
            <strong className="font-semibold text-zinc-100">{children}</strong>
          ),
          em: ({ children }) => (
            <em className="italic text-zinc-200">{children}</em>
          ),
          ul: ({ children }) => (
            <ul className="list-disc space-y-1.5 pl-5 text-zinc-300">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal space-y-1.5 pl-5 text-zinc-300">{children}</ol>
          ),
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-sky-500/60 bg-sky-950/20 px-3 py-2 text-xs leading-relaxed text-zinc-300">
              {children}
            </blockquote>
          ),
          pre: ({ children }) => (
            <pre className="overflow-x-auto rounded-xl border border-zinc-800 bg-zinc-950 p-3 font-mono text-xs leading-relaxed text-sky-200">
              {children}
            </pre>
          ),
          code: ({ className, children }) => {
            const isBlock = Boolean(className);
            if (isBlock) {
              return <code className={className}>{children}</code>;
            }
            return (
              <code className="rounded bg-zinc-800/90 px-1.5 py-0.5 font-mono text-[0.85em] text-sky-300">
                {children}
              </code>
            );
          },
          table: ({ children }) => (
            <div className="overflow-x-auto rounded-xl border border-zinc-800">
              <table className="w-full border-collapse text-left text-xs text-zinc-300">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="border-b border-zinc-800 bg-zinc-900/80 text-zinc-200">
              {children}
            </thead>
          ),
          th: ({ children }) => (
            <th className="px-3 py-2 font-semibold">{children}</th>
          ),
          td: ({ children }) => (
            <td className="border-t border-zinc-800/70 px-3 py-2">{children}</td>
          ),
          hr: () => <hr className="border-zinc-800" />,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
