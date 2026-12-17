import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ApiError, api } from '../api/client';
import { useAuthStore } from '../store/useAuthStore';
import Login from './Login';

const user = { id: 'u1', email: 'ann@example.com', role: 'editor' as const };

beforeEach(() => useAuthStore.setState({ user: null, token: null, isAuthenticated: false }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('Login', () => {
  it('signs in and stores the user and token', async () => {
    const login = vi.spyOn(api.auth, 'login').mockResolvedValue({ access_token: 'tok', user });
    render(<Login />);
    type('Email', ' ann@example.com ');
    type('Password', 'secret-pw');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(useAuthStore.getState().token).toBe('tok'));
    expect(login).toHaveBeenCalledWith({ email: 'ann@example.com', password: 'secret-pw' });
    expect(useAuthStore.getState().user).toEqual(user);
  });

  it("shows the server's message when sign-in fails", async () => {
    vi.spyOn(api.auth, 'login').mockRejectedValue(new ApiError(401, 'Incorrect email or password'));
    render(<Login />);
    type('Email', 'ann@example.com');
    type('Password', 'nope-nope');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Incorrect email or password');
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it('registers only with a long enough, confirmed password', async () => {
    const register = vi.spyOn(api.auth, 'register').mockResolvedValue({ access_token: 'tok', user });
    render(<Login />);
    fireEvent.click(screen.getByRole('button', { name: 'Create an account' }));
    const submit = () => screen.getByRole('button', { name: 'Create account' }) as HTMLButtonElement;
    type('Email', 'ann@example.com');
    type('Password', 'short');
    expect(screen.getByRole('alert').textContent).toMatch(/at least 8/);
    expect(submit().disabled).toBe(true);
    type('Password', 'long-enough');
    type('Confirm password', 'long-enougH');
    expect(screen.getByRole('alert').textContent).toMatch(/do not match/);
    expect(submit().disabled).toBe(true);
    type('Confirm password', 'long-enough');
    expect(submit().disabled).toBe(false);
    fireEvent.click(submit());
    await waitFor(() => expect(register).toHaveBeenCalledWith({ email: 'ann@example.com', password: 'long-enough' }));
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });
});
