import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api, getToken, setToken } from "../api/client";
import { eventTimeFormatters } from "../lib/format";

export interface User {
  username: string;
  role: string;
  time_zone: string;
  // Entra display name. Null for the password admin, and for tokens issued
  // before display names were carried, so always fall back to the username.
  display_name: string | null;
  // The signed-in person's UPN, which is not always the account name: a
  // demo-bound local admin signs in as "admin" but is a directory person.
  upn: string | null;
  // Whether this person may see organisation-wide data. Evaluated per request
  // by the API from the configured Entra group, not baked into the token.
  can_view_org: boolean;
  // Whether this person may see the executive pages (totals and trends with
  // nobody named). True for the organisation view too.
  can_view_exec: boolean;
  /** May read other people's prompt and response text (issue #4). */
  can_read_prompts?: boolean;
  // Whether there is an Entra identity to scope a personal view to. False for
  // the password admin, who therefore lands on the organisation view.
  has_personal_view: boolean;
}

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  ssoError: string | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  eventTime: ReturnType<typeof eventTimeFormatters>;
  setSavedTimeZone: (timeZone: string) => void;
}

const AuthContext = createContext<AuthContextValue>({
  user: null,
  loading: true,
  ssoError: null,
  login: async () => {},
  logout: () => {},
  eventTime: eventTimeFormatters(),
  setSavedTimeZone: () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [ssoError, setSsoError] = useState<string | null>(null);
  const timeZone = user?.time_zone;
  const eventTime = useMemo(() => eventTimeFormatters(timeZone), [timeZone]);

  useEffect(() => {
    let active = true;
    (async () => {
      // A completed Entra sign-in hands the token back in the URL fragment.
      // Fragments never reach the server, so the token cannot appear in access
      // logs or a Referer header. Consume it and strip it from the address bar.
      const hash = window.location.hash;
      if (hash.startsWith("#sso=")) {
        setToken(decodeURIComponent(hash.slice("#sso=".length)));
        window.history.replaceState(null, "", window.location.pathname);
      } else if (hash.startsWith("#sso_error=")) {
        if (active) setSsoError(decodeURIComponent(hash.slice("#sso_error=".length)));
        window.history.replaceState(null, "", window.location.pathname);
      }

      if (getToken()) {
        try {
          const me = await api<User>("/auth/me");
          if (active) setUser(me);
        } catch {
          setToken(null);
        }
      }
      if (active) setLoading(false);
    })();

    const onUnauthorized = () => setUser(null);
    window.addEventListener("cwi:unauthorized", onUnauthorized);
    return () => {
      active = false;
      window.removeEventListener("cwi:unauthorized", onUnauthorized);
    };
  }, []);

  async function login(username: string, password: string) {
    const res = await api<{ access_token: string; username: string; role: string }>(
      "/auth/login",
      { method: "POST", body: JSON.stringify({ username, password }) },
    );
    setToken(res.access_token);
    // Ask the API who this is rather than synthesising a user from the login
    // response: capabilities such as org access are decided server-side.
    setUser(await api<User>("/auth/me"));
  }

  function logout() {
    setToken(null);
    setUser(null);
  }

  function setSavedTimeZone(saved: string) {
    setUser((current) => (current && current.time_zone !== saved ? { ...current, time_zone: saved } : current));
  }

  return (
    <AuthContext.Provider value={{ user, loading, ssoError, login, logout, eventTime, setSavedTimeZone }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
export const useEventTime = () => useAuth().eventTime;
