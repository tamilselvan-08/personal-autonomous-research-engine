import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PasswordInput } from "@/components/ui/input";
import { AuthForm } from "@/features/auth/auth-form";
import {
  ForgotPasswordForm,
  ResetPasswordForm,
  readResetToken,
  resetCapturedToken,
  validateEmail,
  validateNewPassword,
} from "@/features/auth/password-reset";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
const login = vi.fn();
vi.mock("@/hooks/use-auth", () => ({
  useAuth: () => ({ user: null, login, register: vi.fn() }),
}));

const TOKEN = "tok_" + "a".repeat(40);

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));

function stubFetch(routes: Record<string, () => Promise<Response>>) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    const key = Object.keys(routes).find((k) => url.endsWith(k));
    return key ? routes[key]!() : json({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const bodyOf = (fetchMock: ReturnType<typeof vi.fn>, suffix: string) => {
  const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith(suffix));
  return call ? JSON.parse(String((call[1] as RequestInit).body)) : undefined;
};

beforeEach(() => {
  resetCapturedToken();
  window.history.replaceState(null, "", "/");
  login.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

describe("PasswordInput", () => {
  it("shows and hides the password with an accessible button", async () => {
    const user = userEvent.setup();
    render(<PasswordInput id="pw" aria-label="Password" defaultValue="secret-123" />);
    const input = screen.getByLabelText("Password");
    expect(input).toHaveAttribute("type", "password");

    const toggle = screen.getByRole("button", { name: "Show password" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(toggle).toHaveAttribute("aria-controls", "pw");
    await user.click(toggle);
    expect(input).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: "Hide password" })).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "Hide password" }));
    expect(input).toHaveAttribute("type", "password");
  });

  it("works from the keyboard and never submits the form", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <PasswordInput id="pw" aria-label="Password" />
      </form>,
    );
    await user.tab(); // the input
    await user.tab(); // the toggle
    expect(screen.getByRole("button", { name: "Show password" })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "text");
    await user.keyboard(" ");
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
    expect(onSubmit).not.toHaveBeenCalled();
  });
});

describe("AuthForm", () => {
  it("sign in has a password toggle and a Forgot password link", async () => {
    const user = userEvent.setup();
    render(<AuthForm mode="login" />, { wrapper });
    expect(screen.getByRole("link", { name: "Forgot password?" })).toHaveAttribute("href", "/forgot-password");
    await user.type(screen.getByLabelText(/^Password/), "my-pass-123");
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(screen.getByLabelText(/^Password/)).toHaveAttribute("type", "text");
    // Sign-in still sends the same credentials.
    await user.type(screen.getByLabelText(/Email/), "priya@example.com");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(login).toHaveBeenCalledWith("priya@example.com", "my-pass-123");
  });

  it("create account has the toggle and no forgot link", () => {
    render(<AuthForm mode="register" />, { wrapper });
    expect(screen.getByRole("button", { name: "Show password" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Forgot password?" })).toBeNull();
  });
});

describe("ForgotPasswordForm", () => {
  it("validates the email before sending", async () => {
    const fetchMock = stubFetch({});
    const user = userEvent.setup();
    render(<ForgotPasswordForm />, { wrapper });
    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));
    expect(await screen.findByText("Enter the email address of your account.")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Email/), "not-an-email");
    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));
    expect(screen.getByText("Enter a valid email address.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("sends the request and shows the same confirmation for any account", async () => {
    const message = "If an account exists for that email, we've sent a link to reset its password.";
    const fetchMock = stubFetch({ "/auth/forgot-password": () => json({ message }, 202) });
    const user = userEvent.setup();
    render(<ForgotPasswordForm />, { wrapper });
    await user.type(screen.getByLabelText(/Email/), " priya@example.com ");
    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));
    expect(await screen.findByRole("status")).toHaveTextContent(message);
    expect(bodyOf(fetchMock, "/auth/forgot-password")).toEqual({ email: "priya@example.com" });
  });
});

describe("ResetPasswordForm", () => {
  it("validates the link, checks the new password and resets it", async () => {
    window.history.replaceState(null, "", `/reset-password#token=${TOKEN}`);
    const fetchMock = stubFetch({
      "/auth/reset-password/validate": () => json({ valid: true }),
      "/auth/reset-password": () => json({ message: "Your password has been changed." }),
    });
    const user = userEvent.setup();
    render(<ResetPasswordForm />, { wrapper });

    const pw = await screen.findByLabelText(/^New Password/);
    expect(window.location.hash).toBe(""); // token removed from the address bar
    expect(bodyOf(fetchMock, "/auth/reset-password/validate")).toEqual({ token: TOKEN });
    expect(screen.getAllByRole("button", { name: "Show password" })).toHaveLength(2);

    await user.type(pw, "brand-new-pass-1");
    await user.type(screen.getByLabelText(/^Confirm New Password/), "different-pass-1");
    await user.click(screen.getByRole("button", { name: "Reset password" }));
    expect(screen.getByText("The passwords don't match.")).toBeInTheDocument();

    await user.clear(screen.getByLabelText(/^Confirm New Password/));
    await user.type(screen.getByLabelText(/^Confirm New Password/), "brand-new-pass-1");
    await user.click(screen.getByRole("button", { name: "Reset password" }));
    expect(await screen.findByText("Password changed")).toBeInTheDocument();
    expect(bodyOf(fetchMock, "/auth/reset-password")).toEqual({ token: TOKEN, new_password: "brand-new-pass-1" });
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
  });

  it("explains an expired or used link", async () => {
    window.history.replaceState(null, "", `/reset-password#token=${TOKEN}`);
    stubFetch({ "/auth/reset-password/validate": () => json({ valid: false }) });
    render(<ResetPasswordForm />, { wrapper });
    expect(await screen.findByText("This reset link can't be used")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Request a new link" })).toHaveAttribute("href", "/forgot-password");
  });

  it("handles a link without a token", async () => {
    window.history.replaceState(null, "", "/reset-password");
    const fetchMock = stubFetch({});
    render(<ResetPasswordForm />, { wrapper });
    expect(await screen.findByText("This reset link can't be used")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows the server's answer when the token was used meanwhile", async () => {
    window.history.replaceState(null, "", `/reset-password#token=${TOKEN}`);
    stubFetch({
      "/auth/reset-password/validate": () => json({ valid: true }),
      "/auth/reset-password": () =>
        json(
          {
            error: {
              code: "RESET_TOKEN_INVALID",
              message: "This reset link is invalid or has expired. Request a new one.",
              details: {},
              request_id: "r",
            },
          },
          400,
        ),
    });
    const user = userEvent.setup();
    render(<ResetPasswordForm />, { wrapper });
    await user.type(await screen.findByLabelText(/^New Password/), "brand-new-pass-1");
    await user.type(screen.getByLabelText(/^Confirm New Password/), "brand-new-pass-1");
    await user.click(screen.getByRole("button", { name: "Reset password" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("invalid or has expired"));
  });
});

describe("helpers", () => {
  it("validate passwords like the API", () => {
    expect(validateNewPassword("short1", "short1").password).toMatch(/10 characters/);
    expect(validateNewPassword("onlyletterslong", "onlyletterslong").password).toMatch(/Mix/);
    expect(validateNewPassword("1234567890123", "1234567890123").password).toMatch(/Mix/);
    expect(validateNewPassword(" spaced-pass-1", " spaced-pass-1").password).toMatch(/space/);
    expect(validateNewPassword("good-pass-123", "good-pass-124").confirm).toMatch(/match/);
    expect(validateNewPassword("good-pass-123", "good-pass-123")).toEqual({});
  });

  it("read the token from the link and validate emails", () => {
    expect(readResetToken({ hash: "#token=abc", search: "" })).toBe("abc");
    expect(readResetToken({ hash: "", search: "?token=xyz" })).toBe("xyz");
    expect(readResetToken({ hash: "", search: "" })).toBeNull();
    expect(validateEmail("a@b.co")).toBeNull();
    expect(validateEmail("a@b")).toMatch(/valid/);
  });
});
