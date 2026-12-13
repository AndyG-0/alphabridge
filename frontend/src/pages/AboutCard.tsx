import { api } from '../api/client'
import { Card } from '../components/ui'
import { useAsync } from '../hooks'

export const UI_BUILD = { version: __APP_VERSION__, commit: __APP_COMMIT__, channel: __APP_CHANNEL__ }

const short = (sha: string) => (sha ? sha.slice(0, 7) : 'unknown')

/** Which build is running. Warns when the cached UI and the server differ, e.g. after an upgrade before the service worker refreshes. */
export default function AboutCard() {
  const health = useAsync(api.health)
  const srv = health.data
  const skew = srv !== null && (srv.version !== UI_BUILD.version || (!!srv.commit && !!UI_BUILD.commit && srv.commit !== UI_BUILD.commit))
  return (
    <Card title="About this install">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-slate-500">App (UI)</dt>
        <dd>
          {UI_BUILD.version} · {UI_BUILD.channel} · {short(UI_BUILD.commit)}
        </dd>
        <dt className="text-slate-500">Server (API)</dt>
        <dd>{srv ? `${srv.version} · ${srv.channel} · ${short(srv.commit)}` : health.error ? 'unreachable' : 'Loading…'}</dd>
      </dl>
      {skew && (
        <p role="status" className="mt-3 rounded-md bg-amber-50 p-2 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-100">
          The app and the server are different versions. Reload the page to pick up the new app; if this stays, the frontend and backend images are on different
          tags.
        </p>
      )}
    </Card>
  )
}
