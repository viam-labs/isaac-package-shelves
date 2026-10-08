// Connection: the cookie Viam sets for a hosted single_machine app, else VITE_* variables
// from webapp/.env.local for `npm run dev` (never keys in the URL).
import { createRobotClient, GenericServiceClient, type RobotClient } from '@viamrobotics/sdk';

export interface Creds { host: string; apiKeyId: string; apiKey: string; source: string }

function cookie(name: string): string | null {
  const all = ('; ' + document.cookie).split('; ' + name + '=');
  return all.length < 2 ? null : all.pop()!.split(';').shift() ?? null;
}

export function discoverCreds(): Creds | null {
  const segs = window.location.pathname.split('/').filter(Boolean);
  const key = segs[1] || segs[0];
  if (key) {
    const raw = cookie(key);
    if (raw) {
      try {
        const p = JSON.parse(decodeURIComponent(raw));
        if (p.apiKey?.id && p.apiKey?.key)
          return { host: p.hostname || key, apiKeyId: p.apiKey.id, apiKey: p.apiKey.key, source: 'cookie' };
      } catch (e) { console.warn('bad Viam cookie', e); }
    }
  }
  const env = import.meta.env;
  if (env.VITE_HOST && env.VITE_API_KEY_ID && env.VITE_API_KEY)
    return { host: env.VITE_HOST, apiKeyId: env.VITE_API_KEY_ID, apiKey: env.VITE_API_KEY, source: 'env' };
  return null;
}

export async function connect(c: Creds): Promise<RobotClient> {
  return createRobotClient({
    host: c.host,
    credentials: { type: 'api-key', authEntity: c.apiKeyId, payload: c.apiKey },
    signalingAddress: 'https://app.viam.com:443',
  });
}

export type Json = any; // eslint-disable-line @typescript-eslint/no-explicit-any

export class Mailroom {
  private svc: GenericServiceClient;
  readonly clientId = Math.random().toString(36).slice(2, 10);
  constructor(robot: RobotClient, name = 'mailroom') { this.svc = new GenericServiceClient(robot, name); }
  async cmd(command: string, args: Record<string, Json> = {}): Promise<Json> {
    return this.svc.doCommand({ command, client_id: this.clientId, ...args });
  }
}
