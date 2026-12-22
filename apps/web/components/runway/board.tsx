"use client";

import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import type { Arrival, Departure } from "@/lib/api";
import { formatMinor } from "@/lib/money";
import { StatusBadge } from "@/components/status";

function when(day: number): string {
  return day === 0 ? "TODAY" : `+${day}`;
}

// SPEC §8: an airport departures board. Signature moment 3: when a bill's status changes, only that
// row's status flips, like a split-flap board.
export function DeparturesBoard({ departures, currency }: { departures: Departure[]; currency: string }) {
  const reduce = useReducedMotion();
  return (
    <section aria-labelledby="departures" className="rounded-md bg-asphalt p-4 text-[#F7F9F8]">
      <h2 id="departures" className="mb-3 font-mono text-lg font-bold tracking-[0.2em] text-sign-yellow">
        DEPARTURES
      </h2>
      {departures.length === 0 ? (
        <p className="text-sm">No bills in the next 35 days. Add one on the Bills page.</p>
      ) : (
        <table className="w-full border-collapse font-mono text-sm">
          <caption className="sr-only">Bills leaving your account in the next 35 days</caption>
          <thead>
            <tr className="text-left text-xs tracking-widest text-[#F7F9F8]/70">
              <th scope="col" className="pb-2 pr-2 font-normal">DAY</th>
              <th scope="col" className="pb-2 pr-2 font-normal">TO</th>
              <th scope="col" className="hidden pb-2 pr-2 text-right font-normal sm:table-cell">AMOUNT</th>
              <th scope="col" className="pb-2 text-right font-normal">STATUS</th>
            </tr>
          </thead>
          <tbody>
            {departures.map((d) => (
              <tr key={`${d.bill_id}-${d.date}`} className="border-t border-white/10">
                <td className="py-2 pr-2 whitespace-nowrap">{d.overdue ? "LATE" : when(d.day)}</td>
                <td className="py-2 pr-2">
                  <span className="break-words">{d.name}</span>
                  {d.overdue && <span className="ml-2 text-xs text-[#FF8A7F]">OVERDUE</span>}
                  {/* on phones the amount sits under the name, so the board never scrolls sideways */}
                  <span className="block whitespace-nowrap text-[#F7F9F8]/90 sm:hidden">
                    {d.estimate ? "~" : ""}
                    {formatMinor(d.amount_minor, currency)}
                  </span>
                </td>
                <td className="hidden py-2 pr-2 text-right whitespace-nowrap sm:table-cell">
                  {d.estimate ? "~" : ""}
                  {formatMinor(d.amount_minor, currency)}
                </td>
                <td className="py-2 text-right" style={{ perspective: 400 }}>
                  <AnimatePresence mode="popLayout" initial={false}>
                    <motion.span
                      key={d.status}
                      className="inline-block"
                      initial={reduce ? { opacity: 0 } : { rotateX: -90, opacity: 0 }}
                      animate={reduce ? { opacity: 1 } : { rotateX: 0, opacity: 1 }}
                      exit={reduce ? { opacity: 0 } : { rotateX: 90, opacity: 0 }}
                      transition={{ duration: reduce ? 0 : 0.35 }}
                    >
                      <StatusBadge status={d.status} className="px-1.5 text-xs sm:px-2 sm:text-sm" />
                    </motion.span>
                  </AnimatePresence>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export function ArrivalsBoard({ arrivals, currency }: { arrivals: Arrival[]; currency: string }) {
  return (
    <section aria-labelledby="arrivals" className="rounded-md bg-asphalt p-4 text-[#F7F9F8]">
      <h2 id="arrivals" className="mb-3 font-mono text-lg font-bold tracking-[0.2em] text-sign-yellow">
        ARRIVALS
      </h2>
      {arrivals.length === 0 ? (
        <p className="text-sm">No money expected in the next 35 days.</p>
      ) : (
        <table className="w-full border-collapse font-mono text-sm">
          <caption className="sr-only">Money expected in the next 35 days</caption>
          <thead>
            <tr className="text-left text-xs tracking-widest text-[#F7F9F8]/70">
              <th scope="col" className="pb-2 pr-2 font-normal">DAY</th>
              <th scope="col" className="pb-2 pr-2 font-normal">FROM</th>
              <th scope="col" className="pb-2 text-right font-normal">AMOUNT</th>
            </tr>
          </thead>
          <tbody>
            {arrivals.map((a) => (
              <tr key={`${a.income_id}-${a.date}`} className="border-t border-white/10">
                <td className="py-2 pr-2">{when(a.day)}</td>
                <td className="py-2 pr-2">
                  {a.name}
                  {!a.reliable && (
                    <span className="ml-2 text-xs text-[#F7F9F8]/80">POSSIBLE · not counted</span>
                  )}
                </td>
                <td className="py-2 text-right whitespace-nowrap">{formatMinor(a.amount_minor, currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
