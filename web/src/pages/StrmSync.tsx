import { useCallback, useEffect, useMemo, useState } from 'react'
import { CloudSyncOutlined, StopOutlined } from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Modal,
  Progress,
  Radio,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import type { TableProps } from 'antd'
import {
  cancelStrmSync,
  getStrmSyncDirectories,
  getStrmSyncJobs,
  startStrmSync,
} from '../api'
import type { StrmSyncDirectory, StrmSyncJob } from '../api'
import { formatShanghaiDateTime } from '../utils/dateTime'

const { Title, Text } = Typography

const stateMeta: Record<StrmSyncJob['state'], { label: string; color: string }> = {
  queued: { label: '排队中', color: 'default' },
  running: { label: '运行中', color: 'processing' },
  cancellation_requested: { label: '停止中', color: 'warning' },
  completed: { label: '已完成', color: 'success' },
  completed_with_errors: { label: '部分失败', color: 'warning' },
  cancelled: { label: '已取消', color: 'default' },
  failed: { label: '失败', color: 'error' },
}

export default function StrmSync() {
  const [directories, setDirectories] = useState<StrmSyncDirectory[]>([])
  const [directory, setDirectory] = useState('')
  const [strmMode, setStrmMode] = useState('disable')
  const [mode, setMode] = useState<'incremental' | 'rebuild'>('incremental')
  const [jobs, setJobs] = useState<StrmSyncJob[]>([])
  const [loading, setLoading] = useState(true)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      const [directoryResult, jobResult] = await Promise.all([
        getStrmSyncDirectories(),
        getStrmSyncJobs(),
      ])
      setDirectories(directoryResult.items)
      setStrmMode(directoryResult.strm_mode)
      setJobs(jobResult.items)
      setDirectory((current) => current || directoryResult.items[0]?.path || '')
      setError('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    queueMicrotask(() => void load())
    const timer = window.setInterval(() => void getStrmSyncJobs()
      .then((result) => setJobs(result.items))
      .catch((reason: Error) => setError(reason.message)), 2000)
    return () => window.clearInterval(timer)
  }, [load])

  const activeJob = useMemo(
    () => jobs.find((job) => ['queued', 'running', 'cancellation_requested'].includes(job.state)),
    [jobs],
  )
  const disabled = strmMode === 'disable' || !directory || Boolean(activeJob)

  async function start() {
    setStarting(true)
    try {
      await startStrmSync(directory, mode)
      message.success('同步任务已加入后台队列')
      await load()
    } catch (reason) {
      message.error((reason as Error).message)
    } finally {
      setStarting(false)
    }
  }

  function confirmStart() {
    if (mode === 'incremental') {
      void start()
      return
    }
    Modal.confirm({
      title: '确认完整重建 STRM？',
      content: '程序会先扫描完整目录，再覆盖现有 STRM 并删除远端已不存在的旧 STRM。NFO、图片、字幕等元数据不会删除。',
      okText: '开始重建',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: start,
    })
  }

  function confirmCancel(job: StrmSyncJob) {
    Modal.confirm({
      title: '停止当前同步任务？',
      content: '已生成的 STRM 会保留，下次增量同步会从完整目录重新校验。',
      okText: '停止任务',
      okButtonProps: { danger: true },
      cancelText: '继续运行',
      onOk: async () => {
        try {
          await cancelStrmSync(job.id)
          message.success('已请求停止任务')
          await load()
        } catch (reason) {
          message.error((reason as Error).message)
        }
      },
    })
  }

  const columns: TableProps<StrmSyncJob>['columns'] = [
    {
      title: '目录',
      dataIndex: 'directory',
      key: 'directory',
      ellipsis: true,
    },
    {
      title: '模式',
      dataIndex: 'mode',
      key: 'mode',
      width: 100,
      render: (value: StrmSyncJob['mode']) => value === 'incremental' ? '增量' : '重建',
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 90,
      render: (value: StrmSyncJob['source']) => value === 'web' ? 'Web' : 'Telegram',
    },
    {
      title: '状态',
      key: 'state',
      width: 110,
      render: (_, job) => <Tag color={stateMeta[job.state].color}>{stateMeta[job.state].label}</Tag>,
    },
    {
      title: '结果',
      key: 'result',
      width: 260,
      render: (_, job) => (
        <Space direction="vertical" size={0}>
          <Text>{job.message}</Text>
          <Text type="secondary">
            新增 {job.created_files} · 更新 {job.updated_files} · 删除 {job.deleted_files} · 失败 {job.failed_files}
          </Text>
        </Space>
      ),
    },
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: formatShanghaiDateTime,
    },
  ]

  return (
    <div className="page-stack">
      <div className="page-title-row">
        <div>
          <Title level={3}>STRM 同步</Title>
          <Text type="secondary">Web 与 Telegram 共用后台任务；一次只允许一个同步任务，115 请求自动限速</Text>
        </div>
        <Button
          type="primary"
          icon={<CloudSyncOutlined />}
          loading={starting}
          disabled={disabled}
          onClick={confirmStart}
        >
          开始同步
        </Button>
      </div>

      {error && <Alert type="error" showIcon message={error} />}
      {strmMode === 'disable' && (
        <Alert type="warning" showIcon message="STRM 当前已禁用，请先在配置中心启用 strm_302 或 strm_local。" />
      )}

      <Card className="console-card" title="同步设置">
        <div className="strm-sync-settings">
          <div>
            <Text strong>同步目录</Text>
            <Select
              value={directory}
              options={directories.map((item) => ({
                value: item.path,
                label: `${item.category} / ${item.name}：${item.path}`,
              }))}
              onChange={setDirectory}
              disabled={Boolean(activeJob)}
              loading={loading}
              style={{ width: '100%' }}
            />
          </div>
          <div>
            <Text strong>同步模式</Text>
            <Radio.Group
              value={mode}
              onChange={(event) => setMode(event.target.value)}
              disabled={Boolean(activeJob)}
              optionType="button"
              options={[
                { value: 'incremental', label: '增量同步' },
                { value: 'rebuild', label: '完整重建' },
              ]}
            />
          </div>
        </div>
        <Alert
          className="strm-sync-note"
          type={mode === 'rebuild' ? 'warning' : 'info'}
          showIcon
          message={mode === 'rebuild'
            ? '完整重建会重新写入全部 STRM；仍只删除失效的 STRM，不会删除 NFO、图片和字幕。'
            : '增量模式只写入内容发生变化的 STRM，并自动清理远端已不存在的旧 STRM。'}
        />
      </Card>

      {activeJob && (
        <Card className="console-card" title={`当前任务 · ${activeJob.id.slice(0, 8)}`}>
          <div className="strm-sync-progress">
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Space wrap>
                <Tag color={stateMeta[activeJob.state].color}>{stateMeta[activeJob.state].label}</Tag>
                <Text strong>{activeJob.directory}</Text>
              </Space>
              <Progress
                percent={activeJob.total_files
                  ? Math.round((activeJob.processed_files / activeJob.total_files) * 100)
                  : 0}
                status="active"
              />
              <Text type="secondary">
                {activeJob.message} · 已扫描 {activeJob.total_files} · 已处理 {activeJob.processed_files} · 115 请求 {activeJob.request_count}
              </Text>
              <Button
                danger
                size="small"
                icon={<StopOutlined />}
                disabled={activeJob.state === 'cancellation_requested'}
                onClick={() => confirmCancel(activeJob)}
              >
                停止同步
              </Button>
            </Space>
          </div>
        </Card>
      )}

      <Card className="console-card" title="近期同步任务">
        <Table
          className="data-table"
          rowKey="id"
          loading={loading}
          columns={columns}
          dataSource={jobs}
          pagination={{ pageSize: 10 }}
          scroll={{ x: 1040 }}
          expandable={{
            rowExpandable: (job) => job.detail.length > 0,
            expandedRowRender: (job) => (
              <div className="strm-sync-errors">
                {job.detail.map((item, index) => (
                  <Text key={`${item.path}-${index}`} type="danger">
                    {item.path || '任务'}：{item.error}
                  </Text>
                ))}
              </div>
            ),
          }}
        />
      </Card>
    </div>
  )
}
