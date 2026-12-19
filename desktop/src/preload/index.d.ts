import type { NovaBridge } from './index'

declare global {
  interface Window {
    nova: NovaBridge
  }
}

export {}
