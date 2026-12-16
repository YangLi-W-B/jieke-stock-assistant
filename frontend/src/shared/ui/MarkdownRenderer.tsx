import React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

interface Props {
  content: string;
  className?: string;
}

/**
 * XSS-safe GFM Markdown renderer styled for all 3 low-glare Alpha·A themes
 * (graphite / charcoal / paper). Intentionally omits rehype-raw so raw HTML
 * emitted by LLMs is always rendered as harmless text.
 */
export const MarkdownRenderer: React.FC<Props> = ({ content, className = "" }) => {
  if (!content) return null;

  return (
    <div className={`text-xs leading-relaxed t-strong space-y-2 break-words ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => (
            <h1 className="text-sm font-bold t-strong pt-1 pb-1 t-hl-b">{children}</h1>
          ),
          h2: ({ children }) => (
            <h2 className="text-[13px] font-semibold t-strong pt-1.5 pb-0.5 flex items-center gap-1.5">
              <span
                className="inline-block w-1 h-3.5 rounded-full shrink-0"
                style={{ background: "var(--t-accent)" }}
              />
              <span>{children}</span>
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="text-xs font-semibold t-strong pt-1">{children}</h3>
          ),
          h4: ({ children }) => (
            <h4 className="text-xs font-medium t-strong pt-0.5">{children}</h4>
          ),
          p: ({ children }) => <p className="leading-relaxed">{children}</p>,
          strong: ({ children }) => <strong className="font-semibold t-strong">{children}</strong>,
          em: ({ children }) => <em className="italic t-muted">{children}</em>,
          ul: ({ children }) => <ul className="list-disc pl-4 space-y-1">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal pl-4 space-y-1">{children}</ol>,
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          hr: () => <hr className="my-2 border-0 border-t" style={{ borderColor: "var(--t-border)" }} />,
          blockquote: ({ children }) => (
            <blockquote
              className="rounded-r-md px-3 py-2 text-[11px] leading-relaxed t-muted space-y-1"
              style={{
                background: "var(--t-elevated)",
                borderLeft: "3px solid var(--t-accent)",
              }}
            >
              {children}
            </blockquote>
          ),
          table: ({ children }) => (
            <div
              className="overflow-x-auto rounded-lg my-1.5"
              style={{ border: "1px solid var(--t-border)" }}
            >
              <table className="w-full text-[11px] border-collapse">{children}</table>
            </div>
          ),
          thead: ({ children }) => (
            <thead style={{ background: "var(--t-elevated)" }}>{children}</thead>
          ),
          tr: ({ children }) => <tr className="t-hl-b last:border-b-0">{children}</tr>,
          th: ({ children }) => (
            <th className="text-left py-1.5 px-2.5 font-semibold t-muted whitespace-nowrap">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="py-1.5 px-2.5 mono t-strong align-top">{children}</td>
          ),
          code: ({ className: codeClass, children }) => {
            const isBlock = Boolean(codeClass && codeClass.includes("language-"));
            if (isBlock) {
              return (
                <code className={`block mono text-[11px] leading-relaxed ${codeClass ?? ""}`}>
                  {children}
                </code>
              );
            }
            return (
              <code
                className="mono text-[11px] px-1 py-0.5 rounded"
                style={{ background: "var(--t-elevated)", color: "var(--t-accent)" }}
              >
                {children}
              </code>
            );
          },
          pre: ({ children }) => (
            <pre
              className="overflow-x-auto rounded-lg p-2.5 text-[11px] mono"
              style={{ background: "var(--t-bg)", border: "1px solid var(--t-border)" }}
            >
              {children}
            </pre>
          ),
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="underline hover:opacity-80"
              style={{ color: "var(--t-accent)" }}
            >
              {children}
            </a>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
};
