import { useEffect, useState, type FormEvent } from "react";
import { useAuth } from "../auth/AuthContext";
import { ApiError, api } from "../api/client";
import { buildStamp } from "../lib/buildStamp";
import CustomerLogo, { useHasCustomerBranding } from "../components/CustomerLogo";
import { useBranding } from "../branding/BrandingContext";

export default function LoginPage() {
  const { login, ssoError } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // null until /auth/config answers, so neither sign-in option flashes up first.
  const [entraEnabled, setEntraEnabled] = useState<boolean | null>(null);
  const [showPassword, setShowPassword] = useState(false);
  const [build, setBuild] = useState("");
  const { branding } = useBranding();
  const hasCustomerBranding = useHasCustomerBranding();

  // Show the Microsoft sign-in button only once an Entra app registration has
  // been saved in Settings. This works on any host — it asks our own API, not
  // an Azure-specific platform endpoint.
  useEffect(() => {
    (async () => {
      try {
        const cfg = await api<{
          entra_enabled: boolean;
          build_date: string | null;
          build_time: string | null;
        }>("/auth/config");
        setEntraEnabled(cfg.entra_enabled);
        setBuild(buildStamp(cfg.build_date, cfg.build_time));
      } catch {
        // API unreachable: offer the password form rather than nothing.
        setEntraEnabled(false);
      }
    })();
  }, []);

  // Once Entra sign-in is set up, everyone should use it, so the password form
  // (the break-glass admin account) is folded away behind a link rather than
  // removed: it is the way back in if Entra sign-in stops working.
  const passwordVisible = entraEnabled === false || showPassword;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(username, password);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign in failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex h-full w-full">
      {/* Brand panel */}
      <div className={`relative hidden w-1/2 flex-col justify-between overflow-hidden bg-gradient-to-br p-12 text-white lg:flex ${
          // White heading text sits on this gradient and its lightest point is
          // the end stop. For a bright brand colour that falls under 4.5:1, so
          // the server tells us to use deeper stops instead. (The product's own
          // blue measures 4.46:1 here, so this is not a hypothetical branch.)
          branding.gradient_needs_deepening
            ? "from-brand-800 via-brand-700 to-brand-600"
            : "from-brand-700 via-brand-600 to-brand-500"
        }`}>
        <div
          className="pointer-events-none absolute inset-0 opacity-20"
          style={{
            backgroundImage:
              "radial-gradient(circle at 20% 20%, white 0, transparent 40%), radial-gradient(circle at 80% 60%, white 0, transparent 35%)",
          }}
        />
        <div className="relative flex items-center gap-3">
          <img
            src="/app-logo.png"
            alt="Microsoft Copilot Insights"
            className="h-11 w-11 drop-shadow"
          />
          <span className="text-lg font-semibold">Microsoft Copilot Insights</span>
          {/* The customer's logo, at the far right behind a rule, so the row
              reads "this product, for this organisation" rather than as two
              marks competing for the same billing. */}
          {hasCustomerBranding && (
            <span className="ml-auto flex items-center gap-3">
              <span className="h-8 w-px bg-white/30" aria-hidden />
              <CustomerLogo placement="login-panel" />
            </span>
          )}
        </div>
        <div className="relative max-w-xl">
          {/* The panel is half of a 1440-wide window less its padding, so the
              heading has about 620px to sit in and should never wrap (issue
              #58). The paragraph keeps a narrower measure of its own so the
              lines stay a comfortable length to read. */}
          <h1 className="text-3xl font-semibold leading-tight">
            Get more out of Microsoft Copilot
          </h1>
          <p className="mt-4 max-w-md text-brand-100">
            See how Microsoft Copilot is used across your organisation — which apps,
            which people, which teams, and who holds a licence they are not using. Look inside
            the work people hand to Cowork, and get the one change that would most improve
            each brief.
          </p>
        </div>
        <div className="relative text-sm text-brand-100/80">
          Community project · MIT-licensed{build ? ` · ${build}` : ""}
        </div>
      </div>

      {/* Sign-in panel */}
      <div className="flex w-full items-center justify-center px-6 lg:w-1/2">
        <form onSubmit={onSubmit} className="w-full max-w-sm">
          <div className="mb-8 flex flex-col items-center text-center lg:hidden">
            {hasCustomerBranding && (
              <>
                <CustomerLogo placement="login-narrow" />
                <span
                  className="mb-4 mt-4 h-px w-16 bg-slate-200 dark:bg-slate-700"
                  aria-hidden
                />
              </>
            )}
            <img
              src="/app-logo.png"
              alt="Microsoft Copilot Insights"
              className="h-14 w-14 object-contain"
            />
            <div className="mt-3 text-lg font-semibold text-brand-600 dark:text-brand-500">
              Microsoft Copilot Insights
            </div>
          </div>

          <h2 className="text-2xl font-semibold text-slate-900 dark:text-slate-100">
            Welcome back
          </h2>
          <p className="mb-6 mt-1 text-sm text-slate-500 dark:text-slate-400">
            Sign in to continue.
          </p>

          {ssoError && (
            <div
              role="alert"
              className="mb-5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-700/60 dark:bg-amber-900/30 dark:text-amber-200"
            >
              {ssoError}
            </div>
          )}

          {entraEnabled && (
            <a
              href="/auth/oidc/start"
              className="btn-primary flex w-full items-center justify-center gap-2"
            >
              Sign in with Microsoft
            </a>
          )}

          {entraEnabled && !showPassword && (
            <p className="mt-6 text-center text-xs text-slate-500 dark:text-slate-400">
              Microsoft sign-in not working?{" "}
              <button
                type="button"
                onClick={() => setShowPassword(true)}
                className="font-medium text-brand-600 underline-offset-2 hover:underline dark:text-brand-400"
              >
                Use the admin account
              </button>
            </p>
          )}

          {entraEnabled && showPassword && (
            <div className="my-5 flex items-center gap-3 text-xs text-slate-400">
              <div className="h-px flex-1 bg-slate-200 dark:bg-slate-700" />
              or admin sign-in
              <div className="h-px flex-1 bg-slate-200 dark:bg-slate-700" />
            </div>
          )}

          {passwordVisible && (
            <>
              <label
                htmlFor="username"
                className="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300"
              >
                Username
              </label>
              <input
                id="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoFocus
                autoComplete="username"
                className="input mb-4"
              />

              <label
                htmlFor="password"
                className="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300"
              >
                Password
              </label>
              <input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                className="input mb-6"
              />

              {error && (
                <div className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
                  {error}
                </div>
              )}

              <button type="submit" disabled={busy} className="btn-primary w-full">
                {busy ? "Signing in…" : "Sign in"}
              </button>
            </>
          )}

          {entraEnabled === false && (
            <p className="mt-6 text-center text-xs text-slate-400 dark:text-slate-500">
              Protected by your admin password · Entra SSO optional
            </p>
          )}
        </form>
      </div>
    </div>
  );
}
