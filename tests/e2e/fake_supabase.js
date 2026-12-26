// A stand-in for supabase-js in the browser tests (#42). Never shipped: the tests serve it
// in place of /vendor/supabase-*.js (tests/e2e/harness.py, App.new_page).
//
// It offers only what app.js calls (createClient and the auth methods below) and keeps the
// session in localStorage, like the real library. It never goes to the network: every sign-in
// question goes to window.__e2eAuth(action, payload), a function the Python test exposes to
// the page (FakeAuth.handle). That side knows the test accounts and signs each access token
// with the test server's HS256 secret, so our real API checks real tokens.
"use strict";
(() => {
  const KEY = "e2e-fake-supabase-session";
  const load = () => JSON.parse(localStorage.getItem(KEY) || "null");
  const save = (session) => (session ? localStorage.setItem(KEY, JSON.stringify(session)) : localStorage.removeItem(KEY));
  const authError = (message) => ({ name: "AuthApiError", message, status: 400 });

  function createClient() {
    const listeners = new Set();
    const emit = (event, session) => listeners.forEach((cb) => cb(event, session));
    /** Ask the Python side; it answers { session, user, error }. A new session is saved and
     *  announced with `event`, as supabase-js does. */
    async function ask(action, payload, event) {
      const answer = await window.__e2eAuth(action, payload);
      if (answer.error) return { data: { session: null, user: null }, error: authError(answer.error) };
      if (answer.session) { save(answer.session); if (event) emit(event, answer.session); }
      return { data: { session: answer.session || null, user: answer.user || answer.session?.user || null }, error: null };
    }
    const auth = {
      // app.js clears this to force a real refresh (#114); nothing to do here.
      lastRefreshFailure: null,
      onAuthStateChange(cb) {
        listeners.add(cb);
        return { data: { subscription: { unsubscribe: () => listeners.delete(cb) } } };
      },
      async getSession() { return { data: { session: load() }, error: null }; },
      async refreshSession() {
        const s = load();
        if (!s) return { data: { session: null, user: null }, error: { name: "AuthSessionMissingError", message: "Auth session missing!" } };
        return ask("refresh", { email: s.user.email }, "TOKEN_REFRESHED");
      },
      signInWithPassword({ email, password }) { return ask("signIn", { email, password }, "SIGNED_IN"); },
      signUp({ email, password, options }) {
        return ask("signUp", { email, password, data: options?.data || {} }, "SIGNED_IN");
      },
      async signOut() { save(null); emit("SIGNED_OUT", null); return { error: null }; },
      async resetPasswordForEmail() { return { data: {}, error: null }; },
      async updateUser(attrs) {
        const s = load();
        if (!s) return { data: { user: null }, error: authError("Auth session missing!") };
        return ask("updateUser", { email: s.user.email, ...attrs }, "USER_UPDATED");
      },
    };
    // What supabase-js does when Supabase refuses the refresh token: the session goes and
    // SIGNED_OUT is announced, without the app's Log out. Tests call it (review on #466).
    window.__e2eForceSignOut = () => auth.signOut();
    return { auth };
  }
  window.supabase = { createClient };
})();
