import type { Metadata } from "next";
import Link from "next/link";
import { Contact, LegalPage, Section } from "@/components/legal-page";
import { brand } from "@/lib/brand";

export const metadata: Metadata = { title: "Terms" };

export default function TermsPage() {
  return (
    <LegalPage title="Terms" updated="December 28, 2026">
      <p>By creating an account or using the demo, you agree to these terms.</p>
      <Section title="What this is">
        <p>
          {brand.name} helps you keep track of money you tell it about. It isn&apos;t a bank, and it can&apos;t move, hold or
          collect money. Nothing in it is financial, investment, legal or tax advice. For tax questions, check the IRS pages it
          links to or ask a professional.
        </p>
      </Section>
      <Section title="Forecasts can be wrong">
        <p>
          Forecasts are estimates built from what you entered. They miss bills and payments you haven&apos;t added. AI can
          misread a screenshot or get an answer wrong, so check anything that matters before you act on it, and check your
          bank for your real balance.
        </p>
      </Section>
      <Section title="Your account">
        <ul>
          <li>You need to be 18 or older.</li>
          <li>Keep your password to yourself, and use your own account.</li>
          <li>Only add details about other people that they&apos;d be fine with you sharing in the group.</li>
          <li>Don&apos;t try to break in, overload the service, read other people&apos;s data or use it for anything illegal.</li>
        </ul>
        <p>We may close an account that does these things.</p>
      </Section>
      <Section title="Your data">
        <p>
          What you put in stays yours. You let us store and process it to run the service, as the{" "}
          <Link href="/privacy" className="underline underline-offset-4">privacy page</Link> describes. You can export or
          delete it at any time.
        </p>
      </Section>
      <Section title="No promises about uptime">
        <p>
          The service is free and provided as it is. It may be slow, unavailable or stop, and reminders may arrive late or not
          at all. As far as the law allows, we aren&apos;t responsible for losses such as late fees or overdrafts that come from
          relying on it. Nothing here limits rights you have by law.
        </p>
      </Section>
      <Section title="Changes">
        <p>If these terms change in a way that matters, we&apos;ll say so in the app before the change applies.</p>
      </Section>
      <Section title="Questions">
        <Contact />
      </Section>
    </LegalPage>
  );
}
