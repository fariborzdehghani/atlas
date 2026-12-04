"use client";
import {
  createContext,
  useContext,
  useEffect,
  useState,
  useCallback,
  ReactNode,
} from "react";
import { api, API, setCsrf } from "./api";
export type User = {
  id: string;
  name: string;
  username: string;
  role: string;
  active: boolean;
  groups: string[];
};
type Conversation = { id: string; title: string };
type ActiveReply = { conversationId: string; controller: AbortController };
type AppState = {
  user: User | null;
  studioEnabled: boolean;
  loading: boolean;
  refresh: () => Promise<void>;
  conversations: Conversation[];
  addConversation: (conversation: Conversation) => void;
  refreshConversations: () => Promise<void>;
  activeReply: ActiveReply | null;
  setActiveReply: React.Dispatch<React.SetStateAction<ActiveReply | null>>;
  models: any[];
  defaultModel: string;
  modules: Record<string, boolean>;
  refreshModels: () => Promise<void>;
  theme: string;
  toggleTheme: () => void;
  notify: (text: string, error?: boolean) => void;
  branding: { name: string; tagline: string; logo_url: string };
  brandingReady: boolean;
  refreshBranding: () => Promise<void>;
};
const Context = createContext<AppState>(null!);
const brandingCacheKey = "atlas-branding:" + API;
export function useApp() {
  return useContext(Context);
}
export function AppProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null),
    [studioEnabled, setStudioEnabled] = useState(false),
    [loading, setLoading] = useState(true),
    [conversations, setConversations] = useState<Conversation[]>([]),
    [activeReply, setActiveReply] = useState<ActiveReply | null>(null),
    [models, setModels] = useState<any[]>([]),
    [defaultModel, setDefault] = useState(""),
    [modules, setModules] = useState<Record<string, boolean>>({}),
    [theme, setTheme] = useState("light"),
    [toast, setToast] = useState<{ text: string; error: boolean } | null>(null);
  const [branding, setBranding] = useState({
    name: "اطلس",
    tagline: "دستیار دانش سازمانی",
    logo_url: "",
  });
  const [brandingReady, setBrandingReady] = useState(false);
  const refreshBranding = useCallback(async () => {
    try {
      const b = await api("/public/branding", { cache: "no-store" });
      setBranding(b);
      document.title = b.name + " | " + b.tagline;
      if (b.logo_url) localStorage.setItem(brandingCacheKey, JSON.stringify(b));
      else localStorage.removeItem(brandingCacheKey);
    } catch {
      // Retain the cached brand if the public endpoint is unavailable.
    } finally {
      setBrandingReady(true);
    }
  }, []);
  const refreshConversations = useCallback(async () => {
    try {
      setConversations(await api("/conversations"));
    } catch {}
  }, []);
  const addConversation = useCallback((conversation: Conversation) => {
    setConversations((previous) =>
      previous.some(({ id }) => id === conversation.id)
        ? previous
        : [conversation, ...previous],
    );
  }, []);
  const refreshModels = useCallback(async () => {
    try {
      const data = await api("/models");
      setModels(data.models);
      setDefault(data.default);
      setModules(data.modules);
    } catch {}
  }, []);
  const refresh = useCallback(async () => {
    try {
      const data = await api("/auth/me");
      setCsrf(data.csrf);
      setUser(data.user);
      setStudioEnabled(data.studio_enabled === true);
      await Promise.all([refreshConversations(), refreshModels()]);
    } catch {
      setUser(null);
      setStudioEnabled(false);
      setCsrf("");
    } finally {
      setLoading(false);
    }
  }, [refreshConversations, refreshModels]);
  useEffect(() => {
    try {
      const cached = JSON.parse(
        localStorage.getItem(brandingCacheKey) || "null",
      );
      if (
        typeof cached?.logo_url === "string" &&
        cached.logo_url &&
        typeof cached.name === "string" &&
        typeof cached.tagline === "string"
      ) {
        setBranding(cached);
      }
    } catch {}
    refresh();
    refreshBranding();
    const saved = localStorage.getItem("atlas-theme") || "light";
    setTheme(saved);
    document.documentElement.dataset.theme = saved;
  }, [refresh, refreshBranding]);
  useEffect(() => {
    const refreshVisibleBranding = () => {
      if (document.visibilityState === "visible") refreshBranding();
    };
    window.addEventListener("focus", refreshVisibleBranding);
    document.addEventListener("visibilitychange", refreshVisibleBranding);
    return () => {
      window.removeEventListener("focus", refreshVisibleBranding);
      document.removeEventListener("visibilitychange", refreshVisibleBranding);
    };
  }, [refreshBranding]);
  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(id);
  }, [toast]);
  const toggleTheme = () => {
    const next = theme === "light" ? "dark" : "light";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    localStorage.setItem("atlas-theme", next);
  };
  return (
    <Context.Provider
      value={{
        user,
        studioEnabled,
        loading,
        refresh,
        conversations,
        addConversation,
        refreshConversations,
        activeReply,
        setActiveReply,
        models,
        defaultModel,
        modules,
        refreshModels,
        theme,
        toggleTheme,
        branding,
        brandingReady,
        refreshBranding,
        notify: (text, error = false) => setToast({ text, error }),
      }}
    >
      {children}
      {toast && (
        <div
          className={"toast " + (toast.error ? "toast-error" : "")}
          role={toast.error ? "alert" : "status"}
        >
          {toast.text}
          <button onClick={() => setToast(null)} aria-label="بستن اعلان">
            ×
          </button>
        </div>
      )}
    </Context.Provider>
  );
}
