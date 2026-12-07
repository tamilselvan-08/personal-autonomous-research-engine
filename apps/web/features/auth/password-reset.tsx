"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, MailCheck } from "lucide-react";
import Link from "next/link";
import { useState, useSyncExternalStore, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, PasswordInput } from "@/components/ui/input";
import { Spinner } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { ApiError, errorMessage } from "@/lib/api-client";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateEmail(email: string): string | null {
  const value = email.trim();
  if (!value) return "Enter the email address of your account.";
  if (!EMAIL_RE.test(value)) return "Enter a valid email address.";
  return null;
}

/** The same rules the API applies (registration and reset). */
export function validateNewPassword(password: string, confirm: string): { password?: string; confirm?: string } {
  const errors: { password?: string; confirm?: string } = {};
  if (password.length < 10) errors.password = "Use at least 10 characters.";
  else if (password.trim() !== password) errors.password = "Don't start or end with a space.";
  else if (/^\d+$/.test(password) || /^\p{L}+$/u.test(password))
    errors.password = "Mix letters with numbers or symbols.";
  if (!confirm) errors.confirm = "Enter the new password again.";
  else if (confirm !== password) errors.confirm = "The passwords don't match.";
  return errors;
}

/** Reads `#token=…` from the reset link (or `?token=` as a fallback). */
export function readResetToken(location: { hash: string; search: string }): string | null {
  const fromHash = new URLSearchParams(location.hash.replace(/^#/, "")).get("token");
  return fromHash || new URLSearchParams(location.search).get("token");
}

// The token from the reset link, read once in the browser. It is taken out of the address
// bar right away so it isn't left in history or on screen; this module keeps it meanwhile.
let capturedToken: string | null = null;

function tokenSnapshot(): string | null {
  const found = readResetToken(window.location);
  if (found) {
    capturedToken = found;
    window.history.replaceState(null, "", window.location.pathname);
  }
  return capturedToken;
}

const noSubscribe = () => () => {};

/** For tests: forget a previously read token. */
export function resetCapturedToken(): void {
  capturedToken = null;
}

export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    const problem = validateEmail(email);
    setError(problem);
    if (problem || pending) return;
    setPending(true);
    try {
      const result = await api.auth.forgotPassword(email.trim());
      setSent(result.message);
    } catch (e) {
      if (e instanceof ApiError && e.fieldErrors.length) setError("Enter a valid email address.");
      else setFormError(errorMessage(e));
    } finally {
      setPending(false);
    }
  }

  if (sent) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <MailCheck className="size-4 text-primary" aria-hidden /> Check your email
          </CardTitle>
          <CardDescription role="status">{sent}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm text-muted-foreground">
          <p>Didn&apos;t get it? Check your spam folder, or try again in a few minutes.</p>
          <Link href="/login" className="font-medium text-primary hover:underline">
            Back to sign in
          </Link>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Forgot your password?</CardTitle>
        <CardDescription>
          Enter the email address of your account and we&apos;ll send you a link to choose a new
          password.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={onSubmit} className="space-y-4" noValidate>
          <Field id="email" label="Email" error={error ?? undefined} required>
            <Input
              id="email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              aria-invalid={!!error}
              required
              autoFocus
            />
          </Field>
          {formError ? (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          ) : null}
          <Button type="submit" className="w-full" disabled={pending}>
            {pending ? "Sending…" : "Send Reset Link"}
          </Button>
        </form>
        <p className="mt-4 text-center text-sm text-muted-foreground">
          Remembered it?{" "}
          <Link href="/login" className="font-medium text-primary hover:underline">
            Sign in
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}

function InvalidLink() {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">This reset link can&apos;t be used</CardTitle>
        <CardDescription role="alert">
          It may have expired, already been used, or been replaced by a newer link.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Button asChild className="w-full">
          <Link href="/forgot-password">Request a new link</Link>
        </Button>
      </CardContent>
    </Card>
  );
}

export function ResetPasswordForm() {
  // undefined: not read yet (server render); null: the link has no token.
  const token = useSyncExternalStore<string | null | undefined>(noSubscribe, tokenSnapshot, () => undefined);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<{ password?: string; confirm?: string }>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const check = useQuery({
    queryKey: ["reset-token", token],
    queryFn: () => api.auth.validateResetToken(token as string),
    enabled: !!token,
    retry: false,
    staleTime: Infinity,
  });

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    const problems = validateNewPassword(password, confirm);
    setErrors(problems);
    if (Object.keys(problems).length || pending || !token) return;
    setPending(true);
    try {
      const result = await api.auth.resetPassword(token, password);
      capturedToken = null; // used up
      setDone(result.message);
    } catch (e) {
      if (e instanceof ApiError && e.fieldErrors.length) {
        setErrors({ password: e.fieldMessages().new_password ?? "Choose a different password." });
      } else {
        setFormError(errorMessage(e));
      }
    } finally {
      setPending(false);
    }
  }

  if (done) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <CheckCircle2 className="size-4 text-success" aria-hidden /> Password changed
          </CardTitle>
          <CardDescription role="status">{done}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">
            For your security, you&apos;ve been signed out on every device.
          </p>
          <Button asChild className="w-full">
            <Link href="/login">Sign in</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }
  if (token === null) return <InvalidLink />;
  if (token === undefined || check.isPending) {
    return (
      <Card>
        <CardContent className="flex items-center gap-2 py-8 text-sm text-muted-foreground" role="status">
          <Spinner /> Checking your reset link…
        </CardContent>
      </Card>
    );
  }
  if (check.isError) {
    return (
      <Card>
        <CardContent className="space-y-3 py-6">
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(check.error)}
          </p>
          <Button variant="outline" onClick={() => void check.refetch()}>
            Try again
          </Button>
        </CardContent>
      </Card>
    );
  }
  if (!check.data.valid) return <InvalidLink />;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Choose a new password</CardTitle>
        <CardDescription>At least 10 characters, mixing letters with numbers or symbols.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={onSubmit} className="space-y-4" noValidate>
          <Field id="new-password" label="New Password" error={errors.password} required>
            <PasswordInput
              id="new-password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              aria-invalid={!!errors.password}
              required
              maxLength={128}
              autoFocus
            />
          </Field>
          <Field id="confirm-password" label="Confirm New Password" error={errors.confirm} required>
            <PasswordInput
              id="confirm-password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              aria-invalid={!!errors.confirm}
              required
              maxLength={128}
            />
          </Field>
          {formError ? (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          ) : null}
          <Button type="submit" className="w-full" disabled={pending}>
            {pending ? "Saving…" : "Reset password"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
