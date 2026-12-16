"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";

import { BrandLink } from "@/components/BrandLink";
import { CampusOrb } from "@/components/CampusOrb";
import { FIRST_QUESTION_KEY } from "@/lib/api";

export default function HomePage() {
  const router = useRouter();
  const [question, setQuestion] = useState("");

  function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (text) sessionStorage.setItem(FIRST_QUESTION_KEY, text);
    router.push("/candidate");
  }

  return (
    <main className="home">
      <header className="site-header">
        <BrandLink />
        <nav aria-label="Espaces">
          <Link href="/candidate">Espace candidat</Link>
          <Link href="/responsible">Espace responsable</Link>
        </nav>
      </header>

      <section className="home-hero">
        <CampusOrb className="home-orb" />
        <div className="home-copy">
          <h1>
            Votre orientation <em>commence ici.</em>
          </h1>
          <p>
            Formations, admissions, tarifs : interrogez l’assistant de l’IIT et
            de l’ISB, en français, en tunisien ou en arabizi.
          </p>
          <form className="ask-bar" onSubmit={ask}>
            <label className="sr-only" htmlFor="home-question">Votre question</label>
            <input
              id="home-question"
              type="text"
              maxLength={2000}
              autoComplete="off"
              dir="auto"
              placeholder="Quelle formation après mon bac ?"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
            />
            <button className="primary-button">Demander</button>
          </form>
          <p className="home-note">Sans compte. La conversation reste temporaire.</p>
        </div>
      </section>
    </main>
  );
}
