"use client";

import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore, useTransition } from "react";
import { onboard } from "@/app/(app)/actions";
import { parseAmountToMinor } from "@/lib/money";
import { runAction } from "@/lib/run-action";

const COUNTRIES: [string, string, string][] = [
  ["US", "United States", "USD"], ["CA", "Canada", "CAD"], ["GB", "United Kingdom", "GBP"],
  ["IE", "Ireland", "EUR"], ["DE", "Germany", "EUR"], ["FR", "France", "EUR"], ["ES", "Spain", "EUR"],
  ["IN", "India", "INR"], ["AU", "Australia", "AUD"], ["NZ", "New Zealand", "NZD"],
  ["MX", "Mexico", "MXN"], ["BR", "Brazil", "BRL"], ["JP", "Japan", "JPY"], ["SG", "Singapore", "SGD"],
  ["NG", "Nigeria", "NGN"], ["KE", "Kenya", "KES"], ["ZA", "South Africa", "ZAR"], ["PH", "Philippines", "PHP"],
];
const CURRENCIES = [...new Set(COUNTRIES.map((c) => c[2]))].sort();

type Pattern = "regular" | "varies" | "fixed" | "none";
type Help = "spending" | "bills" | "splits" | "taxes";
const FIRST_SCREEN: Record<Help, string> = { spending: "/add", bills: "/", splits: "/splits", taxes: "/more" };

function Choice<T extends string>({ name, options, value, onChange }: { name: string; options: [T, string][]; value: T | null; onChange: (v: T) => void }) {
  return (
    <div role="radiogroup" aria-label={name} className="grid gap-2">
      {options.map(([v, label]) => (
        <label key={v} className={`cursor-pointer rounded-md border-2 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-sign-yellow px-4 py-3 ${value === v ? "border-sign-yellow bg-card font-bold" : "border-current/30"}`}>
          <input type="radio" name={name} value={v} checked={value === v} onChange={() => onChange(v)} className="sr-only" />
          {label}
        </label>
      ))}
    </div>
  );
}

export function Wizard() {
  const router = useRouter();
  const [step, setStep] = useState(1);
  // null = untouched: fall back to a suggestion from the browser's region (never stored silently;
  // the user sees it and can change it or choose "Prefer not to say").
  const region = useSyncExternalStore(
    () => () => {},
    () => new Intl.Locale(navigator.language).maximize().region ?? null,
    () => null,
  );
  const suggested = COUNTRIES.find((c) => c[0] === region);
  const [countryChoice, setCountry] = useState<string | null>(null);
  const [currencyChoice, setCurrency] = useState<string | null>(null);
  const country = countryChoice ?? suggested?.[0] ?? "";
  const currency = currencyChoice ?? suggested?.[2] ?? "";
  const [adult, setAdult] = useState(false);
  const [pattern, setPattern] = useState<Pattern | null>(null);
  const [balance, setBalance] = useState("");
  const [incomeAmount, setIncomeAmount] = useState("");
  const [incomeDate, setIncomeDate] = useState("");
  const [incomeRepeat, setIncomeRepeat] = useState("biweekly");
  const [billName, setBillName] = useState("");
  const [billAmount, setBillAmount] = useState("");
  const [billDate, setBillDate] = useState("");
  const [spend, setSpend] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();

  const finish = (help: Help | null) => {
    setError(null);
    const cur = currency || null;
    // An amount that can't be read is never silently dropped (SPEC §2 rule 8): say which one.
    const unreadable: string[] = [];
    const amount = (text: string, label: string, allowNegative = false) => {
      if (!text.trim() || !cur) return null;
      const value = parseAmountToMinor(text, cur, { allowNegative });
      if (value === null) unreadable.push(label);
      return value;
    };
    const payload: Record<string, unknown> = {
      age_confirmed: true,
      country: country || null,
      home_currency: cur,
      time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      income_pattern: pattern,
      help_first: help,
      balance_minor: amount(balance, "the money in your main account", true),
      daily_spend_estimate_minor: amount(spend, "your daily spending"),
    };
    if (incomeDate) {
      payload.next_income = {
        name: pattern === "fixed" ? "Pension or benefits" : "Paycheck",
        amount_minor: amount(incomeAmount, "the next money in"),
        date: incomeDate,
        repeat: pattern === "regular" || pattern === "fixed" ? incomeRepeat : "once",
      };
    }
    if (billName && billDate) {
      payload.biggest_bill = { name: billName, amount_minor: amount(billAmount, "the bill amount"), due_on: billDate, repeat: "monthly" };
    }
    if (unreadable.length) {
      setError(`We couldn't read ${unreadable.join(", ")}. Use numbers like 1140.50 (balances can be -45 if overdrawn).`);
      setStep(3);
      return;
    }
    start(async () => {
      const r = await runAction(() => onboard(payload));
      if (!r.ok) {
        setError(r.error);
        return;
      }
      router.replace(help ? FIRST_SCREEN[help] : "/");
      router.refresh();
    });
  };

  const next = () => {
    if (step === 1 && !adult) {
      setError("Please confirm you're 18 or older to continue.");
      return;
    }
    setError(null);
    setStep((s) => s + 1);
  };
  const skip = () => {
    setError(null);
    setStep((s) => s + 1);
  };
  const input = "rounded-md border border-current/40 bg-card px-3 py-2 text-base";

  return (
    <section aria-labelledby="wizard-step" className="flex flex-col gap-5">
      <p className="text-sm" aria-live="polite">Step {step} of 4 · every question except the first checkbox can be skipped</p>

      {step === 1 && (
        <>
          <h2 id="wizard-step" className="text-xl font-bold">Where are you?</h2>
          <label className="flex flex-col gap-1">
            <span className="font-bold">Country</span>
            <select value={country} onChange={(e) => {
              setCountry(e.target.value);
              const c = COUNTRIES.find((x) => x[0] === e.target.value);
              if (c) setCurrency(c[2]);
            }} className={input}>
              <option value="">Prefer not to say</option>
              {COUNTRIES.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-bold">Currency you think in</span>
            <select value={currency} onChange={(e) => setCurrency(e.target.value)} className={input}>
              <option value="">Choose later</option>
              {CURRENCIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-3">
            <input type="checkbox" checked={adult} onChange={(e) => setAdult(e.target.checked)} className="size-5" />
            <span>I&apos;m 18 or older</span>
          </label>
        </>
      )}

      {step === 2 && (
        <>
          <h2 id="wizard-step" className="text-xl font-bold">How does money come in?</h2>
          <Choice<Pattern> name="Income" value={pattern} onChange={setPattern} options={[
            ["regular", "A regular paycheck"], ["varies", "It varies"],
            ["fixed", "Fixed (pension or benefits)"], ["none", "Nothing right now"],
          ]} />
        </>
      )}

      {step === 3 && (
        <>
          <h2 id="wizard-step" className="text-xl font-bold">Where things stand</h2>
          {!currency && <p className="text-sm">Pick a currency in step 1 to add amounts.</p>}
          <label className="flex flex-col gap-1">
            <span className="font-bold">Money in your main account now ({currency || "currency?"})</span>
            <input value={balance} onChange={(e) => setBalance(e.target.value)} inputMode="text" placeholder="e.g. 1140 or -45 if overdrawn" className={input} disabled={!currency} />
          </label>
          {pattern !== "none" && (
            <fieldset className="flex flex-col gap-2">
              <legend className="font-bold">Next money in</legend>
              <div className="flex flex-wrap gap-2">
                <input aria-label="Amount" placeholder="Amount" value={incomeAmount} onChange={(e) => setIncomeAmount(e.target.value)} inputMode="decimal" className={`${input} w-32`} disabled={!currency} />
                <input aria-label="Date" type="date" value={incomeDate} onChange={(e) => setIncomeDate(e.target.value)} className={input} />
                {(pattern === "regular" || pattern === "fixed") && (
                  <select aria-label="How often" value={incomeRepeat} onChange={(e) => setIncomeRepeat(e.target.value)} className={input}>
                    <option value="weekly">every week</option>
                    <option value="biweekly">every 2 weeks</option>
                    <option value="monthly">every month</option>
                  </select>
                )}
              </div>
            </fieldset>
          )}
          <fieldset className="flex flex-col gap-2">
            <legend className="font-bold">Biggest upcoming bill</legend>
            <div className="flex flex-wrap gap-2">
              <input aria-label="Bill name" placeholder="Rent, mortgage, phone..." value={billName} onChange={(e) => setBillName(e.target.value)} className={`${input} min-w-0 flex-1`} />
              <input aria-label="Bill amount" placeholder="Amount" value={billAmount} onChange={(e) => setBillAmount(e.target.value)} inputMode="decimal" className={`${input} w-32`} disabled={!currency} />
              <input aria-label="Due date" type="date" value={billDate} onChange={(e) => setBillDate(e.target.value)} className={input} />
            </div>
          </fieldset>
          <label className="flex flex-col gap-1">
            <span className="font-bold">Roughly what you spend a day on everyday things ({currency || "currency?"})</span>
            <input value={spend} onChange={(e) => setSpend(e.target.value)} inputMode="decimal" className={input} disabled={!currency} />
          </label>
        </>
      )}

      {step === 4 && (
        <>
          <h2 id="wizard-step" className="text-xl font-bold">What do you want help with first?</h2>
          <div className="grid gap-2">
            {([["bills", "Upcoming bills"], ["spending", "Spending"], ["splits", "Splitting costs"], ["taxes", "Taxes"]] as [Help, string][]).map(([h, label]) => (
              <button key={h} type="button" disabled={pending} onClick={() => finish(h)} className="rounded-md border-2 border-current/30 px-4 py-3 text-left font-bold hover:border-sign-yellow">
                {label}
              </button>
            ))}
          </div>
          <button type="button" disabled={pending} onClick={() => finish(null)} className="self-start underline underline-offset-4">
            Skip and show my Runway
          </button>
        </>
      )}

      <p role="alert" className="min-h-6 font-bold text-trouble">{error}</p>
      {step < 4 && (
        <div className="flex gap-3">
          <button type="button" onClick={next} className="rounded-md bg-sign-yellow px-5 py-3 font-bold text-asphalt">
            Continue
          </button>
          {step > 1 && (
            <button type="button" onClick={skip} className="rounded-md border-2 border-current px-5 py-3 font-bold">
              Skip this
            </button>
          )}
        </div>
      )}
      {pending && <p role="status">Building your Runway...</p>}
    </section>
  );
}
