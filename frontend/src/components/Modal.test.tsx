import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import Modal from './Modal';

afterEach(cleanup);

describe('Modal', () => {
  it('renders on document.body, outside a transformed ancestor such as the drawer', () => {
    render(<div data-testid="drawer" style={{ transform: 'translateY(0)' }}><Modal title="Report" onClose={() => {}}>body</Modal></div>);
    const overlay = screen.getByRole('dialog').parentElement!;
    expect(overlay.parentElement).toBe(document.body);
    expect(screen.getByTestId('drawer').contains(overlay)).toBe(false);
  });

  it('closes on Escape', () => {
    const onClose = vi.fn();
    render(<Modal title="Report" onClose={onClose}>body</Modal>);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });
});
