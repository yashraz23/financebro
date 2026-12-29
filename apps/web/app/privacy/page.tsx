import type { Metadata } from "next";
import { Contact, LegalPage, Section } from "@/components/legal-page";
import { brand } from "@/lib/brand";

export const metadata: Metadata = { title: "Privacy" };

// SPEC §9: name every outside service that touches user data. Adding one? List it here first.
const SERVICES: { name: string; sees: string }[] = [
  { name: "Supabase", sees: "Stores the database and your login: email address, a scrambled password, and everything you save here." },
  { name: "Render", sees: "Runs the server that does the calculations. Your data passes through it and isn't kept there." },
  { name: "Vercel", sees: "Serves the web pages. What you see on a page passes through it." },
  {
    name: "OpenRouter, and the AI companies it sends requests to",
    sees: "Screenshots you upload, your questions to the Coach with the figures needed to answer them, and the titles, dates and notes of calendar events we check for bills. We only allow companies that say they don't keep or train on it, with one exception, next.",
  },
  {
    name: "Google (reads screenshots)",
    sees: "Google's AI reads the screenshots. It may keep an image that its safety filter flags for up to 90 days.",
  },
  { name: "Google Calendar", sees: "Only if you add a calendar link: we ask Google for that calendar once a day." },
  { name: "Resend", sees: "Your email address and the text of emails we send you." },
  {
    name: "Your browser's notification service (Google, Apple, Mozilla or Microsoft)",
    sees: "Only if you turn on phone notifications: it delivers them. The text is encrypted, so it can't read it.",
  },
  { name: "Cloudflare Turnstile", sees: "Checks that sign-ups come from a person. It sees your IP address and details about your browser." },
];

export default function PrivacyPage() {
  return (
    <LegalPage title="Privacy" updated="December 28, 2026">
      <p>
        The short version: {brand.name} stores what you type, upload or import, uses it to show you your money, and never
        sells it or shows you ads. It never connects to your bank and can&apos;t move money.
      </p>
      <Section title="What we store">
        <ul>
          <li>Your email address, country, currency, time zone, and that you said you&apos;re 18 or older.</li>
          <li>Balances, spending, bills, income and shared expenses you add or confirm.</li>
          <li>Your Coach chat, and the things you asked it to remember.</li>
          <li>Notices we showed you, and how much you&apos;ve used the AI features.</li>
          <li>If you turn them on: a calendar link and the address used for phone notifications. Both are encrypted.</li>
        </ul>
        <p>Please don&apos;t enter Social Security, card or full account numbers. We never need them.</p>
      </Section>
      <Section title="Who else handles it">
        <dl className="flex flex-col gap-3">
          {SERVICES.map((s) => (
            <div key={s.name}>
              <dt className="font-bold">{s.name}</dt>
              <dd>{s.sees}</dd>
            </div>
          ))}
        </dl>
      </Section>
      <Section title="People in your groups">
        <p>
          Members of a group see that group&apos;s shared expenses, who paid, and the name you use there. They can&apos;t see
          anything else of yours.
        </p>
      </Section>
      <Section title="How long we keep it">
        <ul>
          <li>Screenshots: until you confirm or discard them, and never more than 24 hours.</li>
          <li>Notices: 180 days.</li>
          <li>Demo visits: about a day.</li>
          <li>Your email on the waitlist: until you create an account or ask us to remove it.</li>
          <li>Everything else: until you delete it.</li>
        </ul>
      </Section>
      <Section title="Export or delete">
        <p>
          Under More, &ldquo;Export or delete my data&rdquo; gives you a file with everything about you, or deletes your
          account right away. Shared expenses stay for the other people in a group, with the name you used there. A record
          of what the AI features cost stays too, no longer linked to you. Deleted data can remain in database backups until
          those expire, usually within a week or so.
        </p>
      </Section>
      <Section title="Cookies and logs">
        <p>
          We use cookies only to keep you signed in. There is no advertising or tracking. Our own logs never contain your
          messages, images, amounts or shop names. The companies above may log technical details such as IP addresses.
        </p>
      </Section>
      <Section title="Questions">
        <Contact />
      </Section>
    </LegalPage>
  );
}
