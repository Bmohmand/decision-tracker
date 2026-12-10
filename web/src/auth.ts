// GitHub sign-in with Auth.js (#127). Settings come from the environment, as Auth.js reads them:
// AUTH_SECRET, AUTH_GITHUB_ID, AUTH_GITHUB_SECRET (see web/README.md).
import NextAuth from "next-auth";
import GitHub from "next-auth/providers/github";

export const authConfigured = () =>
  Boolean(process.env.AUTH_SECRET && process.env.AUTH_GITHUB_ID && process.env.AUTH_GITHUB_SECRET);

export const { handlers, auth, signIn, signOut } = NextAuth({
  providers: [GitHub],
  session: { strategy: "jwt", maxAge: 8 * 60 * 60 },
  callbacks: {
    // the GitHub login and token live in the encrypted JWT only; the token stays on the server
    // (lib/auth.ts reads it to ask GitHub about push access) and never goes into the session
    // object the browser can fetch
    jwt({ token, account, profile }) {
      if (account?.provider === "github") {
        token.accessToken = account.access_token;
        token.login = typeof profile?.login === "string" ? profile.login : undefined;
      }
      return token;
    },
    session({ session, token }) {
      return { ...session, login: typeof token.login === "string" ? token.login : undefined };
    },
  },
});
