"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, FormEvent, ReactNode, useCallback, useContext, useEffect, useEffectEvent, useRef, useState } from "react";
import { ADMIN_HINT_EVENT, adminRequest, parseSession } from "../../../lib/admin";
import { ADMIN_SECTION } from "../../../lib/sections";
import { Icon } from "../../_components/icons";
import { SiteFooter } from "../../_components/site-footer";
import { SiteHeader } from "../../_components/site-header";

// What a call to the admin API gave: the parsed body, or what went wrong in words for the page.
export type CallResult<T> = { ok: true; status: number; data: T } | { ok: false; status: number; detail: string };
type Post = { body?: unknown };
type Admin = { username: string; call: <T>(path: string, parse: (value: unknown) => T | null, post?: Post) => Promise<CallResult<T>> };

const AdminContext = createContext<Admin | null>(null);

export function useAdmin(): Admin {
  const admin = useContext(AdminContext);
  if (!admin) throw new Error("useAdmin outside the admin shell");
  return admin;
}

// The same words the shopper pages use when the API does not answer at all.
const OFFLINE = "The API did not answer. The free instance may be starting up, which takes about a minute; try again then.";
const EXPIRED = "Your session has ended. The free API forgets sign-ins when it sleeps or restarts, so sign in again.";

async function detailOf(response: Response): Promise<{ detail: string; csrf: boolean }> {
  const body: unknown = await response.json().catch(() => null);
  const record = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  const detail = typeof record.detail === "string" && record.detail.trim() ? record.detail : `The admin API answered ${response.status}.`;
  return { detail, csrf: response.status === 403 && "reason" in record };
}

const PAGES = [
  { href: ADMIN_SECTION.href, label: "Pipelines" },
  { href: ADMIN_SECTION.shopsHref, label: "Shops" },
] as const;

// The admin frame: checks the session, shows the sign-in form when there is none, and gives the
// pages one way to call the API that keeps the CSRF token current and notices an ended session.
export function AdminShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const onShops = pathname.startsWith(ADMIN_SECTION.shopsHref);
  const [state, setState] = useState<"checking" | "offline" | "signed-out" | "signed-in">("checking");
  const [username, setUsername] = useState("");
  const [notice, setNotice] = useState("");
  const csrf = useRef("");
  const heading = useRef<HTMLHeadingElement | null>(null);

  const applySession = useCallback((value: unknown): boolean => {
    const session = parseSession(value);
    if (!session) return false;
    csrf.current = session.csrfToken;
    setUsername(session.username ?? "");
    setState(session.authenticated ? "signed-in" : "signed-out");
    // The API set or removed the Admin tab's cookie; tell the header.
    window.dispatchEvent(new Event(ADMIN_HINT_EVENT));
    return true;
  }, []);

  const checkSession = useCallback(async () => {
    setState("checking");
    try {
      const response = await fetch(...adminRequest("/session"));
      if (!applySession(await response.json().catch(() => null))) setState("offline");
    } catch {
      setState("offline");
    }
  }, [applySession]);

  // The first look at the session; every later change comes from the forms below.
  const firstCheck = useEffectEvent(() => void checkSession());
  useEffect(() => {
    firstCheck();
  }, []);

  const call = useCallback(async function call<T>(path: string, parse: (value: unknown) => T | null, post?: Post, retried = false): Promise<CallResult<T>> {
    let response: Response;
    try {
      response = await fetch(...adminRequest(path, post ? { csrfToken: csrf.current, body: post.body } : undefined));
    } catch {
      return { ok: false, status: 0, detail: OFFLINE };
    }
    if (response.status === 401) {
      setNotice(EXPIRED);
      setState("signed-out");
      window.dispatchEvent(new Event(ADMIN_HINT_EVENT));
      return { ok: false, status: 401, detail: EXPIRED };
    }
    if (!response.ok) {
      const { detail, csrf: stale } = await detailOf(response);
      // A token from before a sign-in elsewhere: fetch the current one and try once more.
      if (stale && !retried) {
        const session = await fetch(...adminRequest("/session")).then((answer) => answer.json()).catch(() => null);
        if (applySession(session) && parseSession(session)?.authenticated) return call(path, parse, post, true);
      }
      return { ok: false, status: response.status, detail: response.status >= 500 && response.status !== 502 && response.status !== 503 ? OFFLINE : detail };
    }
    const data = parse(await response.json().catch(() => null));
    if (data === null) return { ok: false, status: response.status, detail: "The admin API answered in an unexpected form. Reload the page." };
    return { ok: true, status: response.status, data };
  }, [applySession]);

  async function signOut() {
    const result = await call("/logout", parseSession, {});
    if (result.ok) applySession(result.data);
    setNotice(result.ok ? "You are signed out." : result.detail);
  }

  function signedIn(value: unknown) {
    setNotice("");
    applySession(value);
    // Focus the page heading, so keyboard and screen reader users land on the admin.
    requestAnimationFrame(() => heading.current?.focus());
  }

  const title = onShops ? <>Every shop and its <span className="hero-accent">last check.</span></> : <>Keep the catalogue <span className="hero-accent">fresh.</span></>;
  const lede = onShops
    ? "Which shops changed, which saved nothing, and which the config keeps out of the scheduled runs."
    : "Two pipelines visit the shops twice a day. Start one now, see when the next run is due, and check how the last runs went.";

  return (
    <>
      <SiteHeader current="admin" />
      <main id="main" tabIndex={-1} className="admin-main">
        <div className="site-shell">
          {state === "checking" && <p className="admin-checking body-6" role="status">Checking your sign-in…</p>}
          {state === "offline" && (
            <div className="empty-state error-state admin-offline" role="alert">
              <span className="empty-icon" aria-hidden="true"><Icon name="warning-circle" size={24} /></span>
              <h1 className="heading-6">The admin could not reach the API</h1>
              <p className="body-6">{OFFLINE}</p>
              <button className="btn btn-secondary button-md" type="button" onClick={() => void checkSession()}>Try again</button>
            </div>
          )}
          {state === "signed-out" && <SignIn notice={notice} onSignedIn={signedIn} csrfToken={() => csrf.current} refresh={checkSession} />}
          {state === "signed-in" && (
            <AdminContext.Provider value={{ username, call }}>
              <section className="admin-hero" aria-labelledby="admin-title">
                <div className="search-intro">
                  <h1 id="admin-title" ref={heading} tabIndex={-1} className="hero-title heading-5 md:heading-3">{title}</h1>
                  <p className="hero-lede body-3">{lede}</p>
                </div>
                <div className="admin-bar">
                  <nav className="admin-tabs" aria-label="Admin pages">
                    {PAGES.map((page) => <Link key={page.href} className="admin-tab button-sm" href={page.href} aria-current={(page.href === ADMIN_SECTION.shopsHref) === onShops ? "page" : undefined}>{page.label}</Link>)}
                  </nav>
                  <p className="admin-user caption-2">
                    <span>Signed in as <strong>{username}</strong></span>
                    <button className="text-button caption-1" type="button" onClick={() => void signOut()}>Sign out</button>
                  </p>
                </div>
                {notice && <p className="admin-flash body-6" role="status">{notice}</p>}
              </section>
              {children}
            </AdminContext.Provider>
          )}
        </div>
      </main>
      <SiteFooter>
        <p>The admin is for the site&apos;s owner. Runs start on GitHub Actions; shop checks come from the runs themselves.</p>
      </SiteFooter>
    </>
  );
}

function SignIn({ notice, onSignedIn, csrfToken, refresh }: { notice: string; onSignedIn: (value: unknown) => void; csrfToken: () => string; refresh: () => Promise<void> }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    if (!username.trim() || !password) {
      setError("Enter the admin username and password.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const response = await fetch(...adminRequest("/login", { csrfToken: csrfToken(), body: { username: username.trim(), password } }));
      const body: unknown = await response.json().catch(() => null);
      if (response.ok && parseSession(body)?.authenticated) {
        setPassword("");
        onSignedIn(body);
        return;
      }
      const detail = body && typeof body === "object" && "detail" in body && typeof body.detail === "string" ? body.detail : `Sign-in failed (${response.status}).`;
      // A stale security token: fetch a new one; the next press works.
      if (response.status === 403) await refresh();
      setError(response.status === 403 ? "The page's security token was out of date. It is renewed now; sign in again." : detail);
    } catch {
      setError(OFFLINE);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="admin-signin" aria-labelledby="signin-title">
      <h1 id="signin-title" className="hero-title heading-5 md:heading-4">Sign in to the <span className="hero-accent">admin.</span></h1>
      <p className="hero-lede body-6">For the site&apos;s owner: start the crawl pipelines and see how each shop answered. Use the admin username and password set on the API service.</p>
      {notice && <p className="admin-flash body-6" role="status">{notice}</p>}
      <form className="admin-signin-form" onSubmit={submit} noValidate>
        <label className="admin-field">
          <span className="body-5">Username</span>
          <input className="field body-3" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={150} value={username} onChange={(event) => setUsername(event.target.value)} aria-invalid={Boolean(error) || undefined} aria-describedby={error ? "signin-error" : undefined} />
        </label>
        <label className="admin-field">
          <span className="body-5">Password</span>
          <input className="field body-3" type="password" name="password" autoComplete="current-password" maxLength={1024} value={password} onChange={(event) => setPassword(event.target.value)} aria-invalid={Boolean(error) || undefined} aria-describedby={error ? "signin-error" : undefined} />
        </label>
        {error && <p className="admin-error body-6" id="signin-error" role="alert"><Icon name="warning-circle" size={18} />{error}</p>}
        <button className="btn btn-primary button-md admin-signin-submit" type="submit" aria-busy={busy || undefined}>{busy ? "Signing in…" : "Sign in"}</button>
        <p className="admin-hint caption-2">The password is the API&apos;s <code>FASHION_FINDER_ADMIN_PASSWORD</code>. After the free API wakes up from sleep, sign in again.</p>
      </form>
    </section>
  );
}
