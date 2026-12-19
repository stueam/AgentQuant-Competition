import { useLanguage } from '../i18n'
import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { FlaskConical } from 'lucide-react'
import { api, ApiError } from '../api'
import { isPending, smokeQuery } from '../queries'
import { readLocal, validationStorageKey, writeLocal } from '../storage'
import { Feedback } from '../ui'

export function SmokeTest({ scope, id, csrf, open }: Readonly<{ scope: string; id: string; csrf: string; open: boolean }>) {
  const { t } = useLanguage()
  const key = validationStorageKey(scope, 'smoke.' + id)
  const [requestKey, setRequestKey] = useState(() => readLocal(key + '.request'))
  const query = useQuery(smokeQuery(scope, id))
  const start = useMutation({
    mutationFn: () => {
      const token = requestKey ?? crypto.randomUUID()
      setRequestKey(token)
      writeLocal(key + '.request', token)
      return api.smoke(id, token, csrf)
    },
    onSuccess: () => query.refetch(),
    onSettled: (_, error) => {
      if (!error || (error instanceof ApiError && error.status < 500 && error.status !== 408)) {
        writeLocal(key + '.request', null)
        setRequestKey(null)
      }
    },
  })
  const latest = query.data?.latest
  const status = latest?.status
  return <div className="grid gap-2"><button type="button" className="button secondary"
    disabled={start.isPending || (!requestKey && (!query.data?.configured || query.isError || query.data.passed || isPending(latest ?? undefined) || !open))}
    onClick={() => start.mutate()}><FlaskConical size={15} />{requestKey ? t("核实试运行请求") : t("沙箱试运行")}</button>
    {query.data && !query.data.configured && <p>{t("策略沙箱尚未配置")}</p>}
    {status && <p role="status">{({ QUEUED: t("等待沙箱"), RUNNING: t("沙箱运行中"), SUCCEEDED: t("已完成"), FAILED: t("试运行失败") })[status]} {latest?.error && t(latest.error.message)}</p>}
    {query.data?.passed && <p role="status">{t("试运行已通过")}</p>}
    {start.error && <Feedback error={start.error} />}{query.error && <Feedback error={query.error} retry={() => { query.refetch() }} />}
  </div>
}
