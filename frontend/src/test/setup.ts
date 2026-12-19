import "@testing-library/jest-dom/vitest";

// jsdom has no layout: observers never fire, which is what a test without layout expects
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
