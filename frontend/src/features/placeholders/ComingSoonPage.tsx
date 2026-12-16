import React from "react";

interface Props {
  title: string;
  phase: string;
  description: string;
}

export const ComingSoonPage: React.FC<Props> = ({ title, phase, description }) => (
  <div className="t-card p-6 max-w-2xl space-y-2.5">
    <div className="flex items-center gap-2">
      <h1 className="text-base font-semibold t-strong">{title}</h1>
      <span className="px-2 py-0.5 rounded text-xs t-badge-accent">{phase}</span>
    </div>
    <p className="text-xs t-muted leading-relaxed">{description}</p>
  </div>
);
