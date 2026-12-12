import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  CheckCircleOutlined,
  StopOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd'
import type { TableProps } from 'antd'
import { LinkOutlined } from '@ant-design/icons'
import { applyTaskAction, getTaskDetail, getTasks, taskImageUrl } from '../api'
import type { TaskList } from '../api'
import { formatUtcDateTime } from '../utils/dateTime'

const { Title, Text, Paragraph } = Typography

interface Props {
  initialStatus?: 'all' | 'pending' | 'manual' | 'ignored' | 'archived'
}

const retryStateMeta = {
  completed: {
    label: '已完成',
    color: 'success',
    tooltip: '任务已完成。',
  },
  manual: {
    label: '需人工',
    color: 'warning',
    tooltip: '自动处理已暂停，请人工选择重新提交或忽略。',
  },
  ignored: {
    label: '已忽略',
    color: 'default',
    tooltip: '该任务已停止自动提交。',
  },
  archived: {
    label: '已归档',
    color: 'default',
    tooltip: '任务已移入长期归档，不参与日常自动处理。',
  },
  cooldown: {
    label: '冷却中',
    color: 'blue',
    tooltip: '冷却结束后只会重新检查任务，不保证一定再次提交。',
  },
  waiting_retry: {
    label: '等待重试',
    color: 'processing',
    tooltip: '等待下一次定时检查；若仍需要提交，会重新提交。',
  },
  retry_exhausted: {
    label: '重试已达上限',
    color: 'error',
    tooltip: '已达到自动提交次数上限，不会再次自动提交。',
  },
  processing: {
    label: '115处理中',
    color: 'processing',
    tooltip: '任务仍在等待 115 处理，期间暂停重复提交。',
  },
} as const

export default function Tasks({ initialStatus = 'manual' }: Props) {
  const [data, setData] = useState<TaskList | null>(null)
  const [status, setStatus] = useState<
    'all' | 'pending' | 'manual' | 'ignored' | 'archived'
  >(initialStatus)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [keyword, setKeyword] = useState('')
  const [debouncedKeyword, setDebouncedKeyword] = useState('')
  const [loading, setLoading] = useState(true)
  const [actionLoading, setActionLoading] = useState(false)
  const [selectedMagnets, setSelectedMagnets] = useState<string[]>([])
  const [error, setError] = useState('')
  const [expandedDetails, setExpandedDetails] = useState<Record<string, TaskList['items'][number]>>({})
  const [loadingDetails, setLoadingDetails] = useState<string[]>([])

  const loadTasks = useCallback(async () => {
    setLoading(true)
    try {
      setData(await getTasks(page, pageSize, status, debouncedKeyword))
      setError('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }, [page, pageSize, status, debouncedKeyword])

  useEffect(() => {
    const timeout = window.setTimeout(() => {
      setPage(1)
      setDebouncedKeyword(keyword)
    }, 300)
    return () => window.clearTimeout(timeout)
  }, [keyword])

  useEffect(() => {
    queueMicrotask(() => void loadTasks())
  }, [loadTasks])

  const filtered = useMemo(() => data?.items ?? [], [data])

  const retryableMagnets = selectedMagnets.filter((magnet) =>
    filtered.some(
      (item) =>
        item.magnet === magnet &&
        (item.needs_manual === 1 ||
          item.needs_manual === -1 ||
          item.retry_state === 'archived') &&
        !item.completed_at,
    ),
  )
  const ignorableMagnets = retryableMagnets.filter((magnet) =>
    filtered.some(
      (item) =>
        item.magnet === magnet &&
        item.needs_manual === 1 &&
        item.retry_state !== 'archived',
    ),
  )
  const archivableMagnets = selectedMagnets.filter((magnet) =>
    filtered.some(
      (item) =>
        item.magnet === magnet &&
        [1, -1].includes(item.needs_manual) &&
        ['manual', 'ignored'].includes(item.retry_state) &&
        !item.completed_at,
    ),
  )

  function confirmAction(action: 'retry' | 'ignore' | 'archive', all = false) {
    const magnets = all
      ? null
      : action === 'retry'
        ? retryableMagnets
        : action === 'archive'
          ? archivableMagnets
          : ignorableMagnets
    if (!all && magnets && magnets.length === 0) {
      message.warning('请先选择可操作的任务')
      return
    }
    const scope = magnets
      ? `已选择的 ${magnets.length} 个任务`
      : action === 'archive'
        ? '全部已忽略任务'
        : '全部待人工处理任务'
    Modal.confirm({
      title:
        action === 'retry'
          ? '确认重新提交任务？'
          : action === 'archive'
            ? '确认归档任务？'
            : '确认忽略任务？',
      content:
        action === 'retry'
          ? `${scope}将重置提交次数，并在下一次定时任务中重新提交，可能再次消耗离线额度。`
          : action === 'archive'
            ? `${scope}将移入独立归档表，长期保留且不会参与日常任务查询，之后仍可恢复重试。`
            : `${scope}将停止自动提交且不再继续消耗额度，记录仍会保留。`,
      okText:
        action === 'retry'
          ? '确认重试'
          : action === 'archive'
            ? '确认归档'
            : '确认忽略',
      okButtonProps: { danger: action !== 'retry' },
      cancelText: '取消',
      onOk: async () => {
        setActionLoading(true)
        try {
          const result = await applyTaskAction(action, magnets)
          message.success(
            result.affected
              ? `已${action === 'retry' ? '恢复重试' : action === 'archive' ? '归档' : '忽略'} ${result.affected} 个任务`
              : '任务已被其他流程处理',
          )
          setSelectedMagnets([])
          await loadTasks()
        } catch (reason) {
          message.error((reason as Error).message)
        } finally {
          setActionLoading(false)
        }
      },
    })
  }

  function confirmActionForMagnet(
    action: 'retry' | 'ignore' | 'archive',
    magnet: string,
  ) {
    Modal.confirm({
      title:
        action === 'retry'
          ? '确认重新提交这个任务？'
          : action === 'archive'
            ? '确认归档这个任务？'
            : '确认忽略这个任务？',
      content:
        action === 'retry'
          ? '任务会重置提交次数，并在下一次定时任务中重新提交。'
          : action === 'archive'
            ? '任务将移入独立归档表，长期保留并停止参与日常查询。'
            : '任务将停止自动提交，不再继续消耗离线额度。',
      okText:
        action === 'retry'
          ? '确认重试'
          : action === 'archive'
            ? '确认归档'
            : '确认忽略',
      okButtonProps: { danger: action !== 'retry' },
      cancelText: '取消',
      onOk: async () => {
        setActionLoading(true)
        try {
          const result = await applyTaskAction(action, [magnet])
          message.success(
            result.affected
              ? `任务已${action === 'retry' ? '恢复重试' : action === 'archive' ? '归档' : '忽略'}`
              : '任务已被其他流程处理',
          )
          setSelectedMagnets([])
          setExpandedDetails((details) => {
            const next = { ...details }
            delete next[magnet]
            return next
          })
          await loadTasks()
        } catch (reason) {
          message.error((reason as Error).message)
        } finally {
          setActionLoading(false)
        }
      },
    })
  }

  const columns: TableProps<TaskList['items'][number]>['columns'] = [
    {
      title: '资源',
      dataIndex: 'title',
      key: 'title',
      ellipsis: true,
      render: (title: string, record) => (
        <Space direction="vertical" size={2}>
          <a
            className="task-source-link task-title-button"
            href={record.source_url || undefined}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(event) => {
              event.stopPropagation()
              if (!record.source_url) {
                event.preventDefault()
                message.warning('该任务没有可用的来源页面')
              }
            }}
          >
              <Text strong>{title || '未命名任务'}</Text>
              <LinkOutlined />
          </a>
          <Text type="secondary" ellipsis={{ tooltip: record.save_path }}>
            {record.save_path || '未设置保存目录'}
          </Text>
        </Space>
      ),
    },
    {
      title: '状态',
      key: 'status',
      width: 140,
      render: (_, record) => {
        const meta = retryStateMeta[record.retry_state]
        return (
          <Tooltip title={meta.tooltip}>
            <Tag color={meta.color}>{meta.label}</Tag>
          </Tooltip>
        )
      },
    },
    {
      title: '自动提交',
      key: 'retry_count',
      width: 110,
      render: (_, record) => `${record.retry_count} / ${record.max_submit_attempts}`,
    },
    {
      title: '最后更新',
      dataIndex: 'last_seen_at',
      key: 'last_seen_at',
      width: 180,
      render: formatUtcDateTime,
    },
    {
      title: '下一动作',
      key: 'next_action',
      width: 240,
      render: (_, record) => {
        if (record.retry_state === 'cooldown') {
          return `冷却结束后检查：${formatUtcDateTime(record.next_retry_at)}`
        }
        if (record.retry_state === 'waiting_retry') {
          return `定时检查：${formatUtcDateTime(record.next_retry_at)}`
        }
        if (record.retry_state === 'retry_exhausted') return '不再自动重试'
        if (record.retry_state === 'processing') return '等待 115 处理'
        if (record.retry_state === 'manual') return '等待人工处理'
        if (record.retry_state === 'ignored') return '已停止自动重试'
        if (record.retry_state === 'archived') return '已移入长期归档'
        return '-'
      },
    },
  ]

  return (
    <div className="page-stack">
      <div className="page-title-row">
        <div>
          <Title level={3}>任务中心</Title>
          <Text type="secondary">可处理自动重试耗尽后的任务；操作与 Telegram `/rl` 使用同一数据库状态</Text>
        </div>
        <Space wrap>
          <Button
            icon={<CheckCircleOutlined />}
            disabled={!retryableMagnets.length}
            loading={actionLoading}
            onClick={() => confirmAction('retry')}
          >
            重试已选
          </Button>
          <Button
            danger
            icon={<StopOutlined />}
            disabled={!ignorableMagnets.length}
            loading={actionLoading}
            onClick={() => confirmAction('ignore')}
          >
            忽略已选
          </Button>
          <Button
            disabled={!archivableMagnets.length}
            loading={actionLoading}
            onClick={() => confirmAction('archive')}
          >
            归档已选
          </Button>
          {status === 'manual' && (
            <>
              <Button loading={actionLoading} onClick={() => confirmAction('retry', true)}>
                全部重试
              </Button>
              <Button danger loading={actionLoading} onClick={() => confirmAction('ignore', true)}>
                全部忽略
              </Button>
            </>
          )}
          {status === 'ignored' && (
            <Button loading={actionLoading} onClick={() => confirmAction('archive', true)}>
              全部归档
            </Button>
          )}
        </Space>
      </div>
      {error && <Alert type="error" showIcon message={error} />}
      <Card className="console-card">
        <Space className="table-toolbar" wrap>
          <Select
            value={status}
            style={{ width: 150 }}
            onChange={(value) => {
              setPage(1)
              setStatus(value)
              setSelectedMagnets([])
            }}
            options={[
              { value: 'all', label: '全部任务' },
              { value: 'pending', label: '处理中' },
              { value: 'manual', label: '需人工处理' },
              { value: 'ignored', label: '已忽略' },
              { value: 'archived', label: '已归档' },
            ]}
          />
          <Input
            allowClear
            placeholder="搜索标题或保存目录"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            style={{ width: 260 }}
          />
          <Text type="secondary">当前页 {filtered.length} 条，共 {data?.total ?? 0} 条</Text>
        </Space>
        <Table
          className="data-table"
          rowKey="magnet"
          loading={loading}
          dataSource={filtered}
          columns={columns}
          rowSelection={{
            selectedRowKeys: selectedMagnets,
            onChange: (keys) => setSelectedMagnets(keys.map(String)),
            getCheckboxProps: (record) => ({
              disabled:
                ![1, -1].includes(record.needs_manual) ||
                Boolean(record.completed_at),
            }),
          }}
          pagination={{
            current: page,
            pageSize,
            total: data?.total,
            showSizeChanger: true,
            onChange: (nextPage, nextSize) => {
              setPage(nextPage)
              setPageSize(nextSize)
              setSelectedMagnets([])
            },
          }}
          scroll={{ x: 920 }}
          expandable={{
            onExpand: (expanded, record) => {
              if (!expanded || expandedDetails[record.magnet]) return
              setLoadingDetails((items) => [...items, record.magnet])
              getTaskDetail(record.magnet)
                .then((detail) =>
                  setExpandedDetails((items) => ({
                    ...items,
                    [record.magnet]: detail,
                  })),
                )
                .catch((reason: Error) => message.error(reason.message))
                .finally(() =>
                  setLoadingDetails((items) =>
                    items.filter((item) => item !== record.magnet),
                  ),
                )
            },
            expandedRowRender: (record) => {
              const loaded = expandedDetails[record.magnet]
              if (!loaded && loadingDetails.includes(record.magnet)) {
                return <Text type="secondary">正在加载资源详情…</Text>
              }
              const detail = loaded?.source_detail
              return (
                <div className="task-expanded">
                  <div className="task-expanded-poster-column">
                    {(detail?.local_poster_path || detail?.poster_url) ? (
                      <a
                        className="task-expanded-poster"
                        href={loaded?.source_url ?? detail.poster_url ?? undefined}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        <img
                          src={
                            detail.local_poster_path
                              ? taskImageUrl(detail.local_poster_path)
                              : detail.poster_url || ''
                          }
                          alt={record.title || '资源封面'}
                          onError={(event) => {
                            if (detail.poster_url && event.currentTarget.src !== detail.poster_url) {
                              event.currentTarget.src = detail.poster_url
                            }
                          }}
                        />
                      </a>
                    ) : (
                      <div className="task-expanded-poster task-expanded-poster-empty">
                        无封面
                      </div>
                    )}
                  </div>
                  <div className="task-expanded-body">
                    <div className="task-expanded-meta">
                      {detail?.source && <Tag color="blue">{detail.source}</Tag>}
                      {detail?.category && <Tag>{detail.category}</Tag>}
                      {detail?.number && <Tag>{detail.number}</Tag>}
                      {detail?.movie_type && <Tag>{detail.movie_type}</Tag>}
                      {detail?.size && <Tag>{detail.size}</Tag>}
                    </div>
                    {detail?.publish_date && (
                      <Text type="secondary">发布日期：{detail.publish_date}</Text>
                    )}
                    {detail?.actress && (
                      <Text type="secondary">演员：{detail.actress}</Text>
                    )}
                    {detail?.description && (
                      <Paragraph className="task-description" ellipsis={{ rows: 4, expandable: true }}>
                        {detail.description.replace(/\*\*/g, '').replace(/`/g, '')}
                      </Paragraph>
                    )}
                    <Paragraph copyable={{ text: record.magnet }} className="magnet-detail">
                      {record.magnet}
                    </Paragraph>
                    <Space className="task-expanded-actions">
                      <Button
                        type="primary"
                        icon={<CheckCircleOutlined />}
                        disabled={
                          ![1, -1].includes(record.needs_manual) &&
                          record.retry_state !== 'archived'
                        }
                        onClick={() => confirmActionForMagnet('retry', record.magnet)}
                      >
                        重试
                      </Button>
                      <Button
                        danger
                        icon={<StopOutlined />}
                        disabled={record.needs_manual !== 1}
                        onClick={() => confirmActionForMagnet('ignore', record.magnet)}
                      >
                        忽略
                      </Button>
                      <Button
                        disabled={!['manual', 'ignored'].includes(record.retry_state)}
                        onClick={() => confirmActionForMagnet('archive', record.magnet)}
                      >
                        归档
                      </Button>
                    </Space>
                  </div>
                </div>
              )
            },
          }}
        />
      </Card>
    </div>
  )
}
