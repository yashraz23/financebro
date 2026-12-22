"use client";

import { motion, useReducedMotion } from "motion/react";
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { Departure, Status } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { statusColor } from "@/components/status";

const PAD = { left: 10, right: 10, top: 18, bottom: 30 };

type Props = {
  expected: number[];
  cautious: number[];
  bent?: { expected: number[]; cautious: number[] }; // what-if lines, computed by the API
  buffer: number;
  currency: string;
  today: string;
  departures: Departure[];
};

function dayLabel(today: string, day: number): string {
  const d = new Date(`${today}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + day);
  return d.toLocaleDateString("en", { month: "short", day: "numeric", timeZone: "UTC" });
}

// SPEC §8 signature moment 1: a wide 35-day track; drag along it to see any day; bills are gates.
export function RunwayChart({ expected, cautious, bent, buffer, currency, today, departures }: Props) {
  // Every number drawn here comes from the API (SPEC §2 rule 1); the chart only positions them.
  const reduce = useReducedMotion();
  const [day, setDay] = useState(0);
  const svgRef = useRef<SVGSVGElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  // Draw at the real width so text and lines keep their size on a 390px phone (no letterboxing).
  const [W, setW] = useState(700);
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setW(Math.max(280, Math.round(entry.contentRect.width))));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const H = W < 520 ? 220 : 260;
  const titleId = useId();
  const days = expected.length - 1;
  const shownLine = bent?.expected ?? expected;
  const shownCautious = bent?.cautious ?? cautious;

  const { x, y, path } = useMemo(() => {
    const all = [...expected, ...cautious, ...(bent?.expected ?? []), ...(bent?.cautious ?? []), buffer, 0];
    const lo = Math.min(...all);
    const hi = Math.max(...all);
    const span = hi - lo || 1;
    const xs = (d: number) => PAD.left + (d * (W - PAD.left - PAD.right)) / days;
    const ys = (v: number) => PAD.top + ((hi - v) * (H - PAD.top - PAD.bottom)) / span;
    const toPath = (line: number[]) => line.map((v, d) => `${d ? "L" : "M"}${xs(d).toFixed(1)},${ys(v).toFixed(1)}`).join(" ");
    return { x: xs, y: ys, path: toPath };
  }, [expected, cautious, bent, buffer, days, W, H]);

  const pick = (e: PointerEvent<SVGRectElement>) => {
    const box = svgRef.current?.getBoundingClientRect();
    if (!box) return;
    const fraction = (e.clientX - box.left) / box.width;
    const d = Math.round(((fraction * W - PAD.left) / (W - PAD.left - PAD.right)) * days);
    setDay(Math.max(0, Math.min(days, d)));
  };

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const next =
      e.key === "ArrowRight" ? day + 1 : e.key === "ArrowLeft" ? day - 1 : e.key === "Home" ? 0 : e.key === "End" ? days : null;
    if (next === null) return;
    e.preventDefault();
    setDay(Math.max(0, Math.min(days, next)));
  };

  const readout = `${day === 0 ? "Today" : `Day +${day}`}, ${dayLabel(today, day)}: about ${formatMinor(shownLine[day], currency, { whole: true })}, cautious ${formatMinor(shownCautious[day], currency, { whole: true })}`;
  const transition = { duration: reduce ? 0 : 0.6, ease: "easeInOut" as const };

  return (
    <div
      role="slider"
      tabIndex={0}
      aria-labelledby={titleId}
      aria-valuemin={0}
      aria-valuemax={days}
      aria-valuenow={day}
      aria-valuetext={readout}
      onKeyDown={onKey}
      className="rounded-md outline-offset-4 focus-visible:outline-2 focus-visible:outline-sign-yellow"
    >
      <p id={titleId} className="sr-only">
        Balance over the next {days} days. Use the arrow keys to move through the days.
      </p>
      <p className="mb-2 font-mono text-sm" aria-hidden>
        {readout}
      </p>
      <div ref={wrapRef} className="w-full">
      <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} width={W} height={H} className="block w-full touch-none" aria-hidden>
        {/* $0 and buffer guides */}
        <line x1={PAD.left} x2={W - PAD.right} y1={y(0)} y2={y(0)} stroke="var(--trouble)" strokeWidth={1.5} />
        <text x={W - PAD.right} y={y(0) - 4} textAnchor="end" className="fill-current text-[11px]">
          {formatMinor(0, currency, { whole: true })}
        </text>
        {buffer > 0 && (
          <>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(buffer)} y2={y(buffer)} stroke="var(--sign-yellow)" strokeWidth={1.5} strokeDasharray="6 5" />
            <text x={PAD.left + 4} y={y(buffer) - 4} textAnchor="start" className="fill-current text-[11px]">
              buffer
            </text>
          </>
        )}
        {/* week ticks */}
        {[0, 7, 14, 21, 28, 35].filter((d) => d <= days).map((d) => (
          <text key={d} x={x(d)} y={H - 8} textAnchor={d === 0 ? "start" : d === days ? "end" : "middle"} className="fill-current text-[11px] font-mono">
            {d === 0 ? "today" : `+${d}`}
          </text>
        ))}
        {/* bills are gates on the track */}
        {departures.map((b) => (
          <rect key={`${b.bill_id}-${b.date}`} x={x(b.day) - 3} y={H - PAD.bottom + 2} width={6} height={10} fill={statusColor(b.status as Status)} />
        ))}
        {/* cautious line */}
        <motion.path
          key={`cautious-${W}-${H}`} /* remount on resize: only a what-if animates */
          initial={false}
          animate={{ d: path(shownCautious) }}
          transition={transition}
          fill="none"
          stroke="var(--sky)"
          strokeWidth={2}
          strokeDasharray="5 5"
          opacity={0.8}
        />
        {/* before-line stays faintly visible while a what-if is shown */}
        {bent && <path d={path(expected)} fill="none" stroke="currentColor" strokeWidth={1.5} opacity={0.25} />}
        <motion.path
          key={`expected-${W}-${H}`} /* remount on resize: only a what-if animates */
          initial={false}
          animate={{ d: path(shownLine) }}
          transition={transition}
          fill="none"
          stroke="var(--sky)"
          strokeWidth={3.5}
          strokeLinejoin="round"
        />
        {/* scrub marker */}
        <line x1={x(day)} x2={x(day)} y1={PAD.top - 6} y2={H - PAD.bottom} stroke="currentColor" strokeWidth={1} opacity={0.5} />
        <circle cx={x(day)} cy={y(shownLine[day])} r={5} fill="var(--sign-yellow)" stroke="var(--asphalt)" strokeWidth={2} />
        <rect
          x={0}
          y={0}
          width={W}
          height={H}
          fill="transparent"
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId);
            pick(e);
          }}
          onPointerMove={(e) => {
            if (e.buttons || e.pointerType === "mouse") pick(e);
          }}
        />
      </svg>
      </div>
    </div>
  );
}
