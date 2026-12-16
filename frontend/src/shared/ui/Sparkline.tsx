import React from "react";

interface Props {
  points: number[];
  isUp: boolean;
  width?: number;
  height?: number;
}

export const Sparkline: React.FC<Props> = ({ points, isUp, width = 42, height = 16 }) => {
  const data = points.length >= 2 ? points : isUp ? [4, 7, 6, 10, 12, 14] : [14, 12, 13, 9, 7, 4];
  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min || 1;
  const step = width / (data.length - 1);
  const d = data
    .map((v, idx) => {
      const x = (idx * step).toFixed(1);
      const y = (height - 2 - ((v - min) / span) * (height - 4)).toFixed(1);
      return `${idx === 0 ? "M" : "L"} ${x} ${y}`;
    })
    .join(" ");

  return (
    <svg viewBox={`0 0 ${width} ${height}`} style={{ width, height }} className="shrink-0">
      <path
        d={d}
        fill="none"
        stroke={isUp ? "var(--t-up)" : "var(--t-down)"}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
};
