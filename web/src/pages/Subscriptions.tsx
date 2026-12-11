import { useEffect, useState } from 'react'
import { PlayCircleOutlined } from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Modal,
  Progress,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import type { TableProps } from 'antd'
import { getOperations, getSubscriptions, runSubscription } from '../api'
import type { Operation, Subscription } from '../api'
import { formatShanghaiDateTime } from '../utils/dateTime'

const { Title, Text } = Typography

const ruleCards = [
  {
    title: 'AV 日更 / 涩花',
    content: '按配置的 5 位 Cron 自动运行，Web 和 Telegram 也可手动触发。',
  },
  {
    title: 'JavBus RSS',
    content: '仅手动触发。最新只取首页；其他类别分页抓取，可设置单次最大入库数。需要查询参数时会要求输入女优、厂商等关键词。',
  },
  {
    title: '草榴 RSS',
    content: '仅手动触发。逐个读取已配置版块的 today RSS，只保留有效单部影片条目；没有独立数量上限。',
  },
]

export default function Subscriptions() {
  const [items, setItems] = useState<Subscription[]>([])
  const [operations, setOperations] = useState<Operation[]>([])
  const [loading, setLoading] = useState(true)
  const [running, setRunning] = useState<string[]>([])
  const [error, setError] = useState('')

  async function load() {
    try {
      const [subscriptionResult, operationResult] = await Promise.all([
        getSubscriptions(),
        getOperations(),
      ])
      setItems(subscriptionResult.items)
      setOperations(operationResult.items)
      setRunning(operationResult.items.filter((item) => item.state === 'running').map((item) => item.source_id))
      setError('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    queueMicrotask(() => void load())
    const timer = window.setInterval(() => void load(), 5000)
    return () => window.clearInterval(timer)
  }, [])

  function confirmRun(record: Subscription) {
    Modal.confirm({
      title: `立即运行 ${record.name}？`,
      content: '任务将在后台执行，结果可在页面下方查看。运行期间禁止同一订阅重复启动。',
      okText: '立即运行',
      cancelText: '取消',
      onOk: async () => {
        try {
          await runSubscription(record.id)
          message.success(`${record.name} 已加入后台任务`)
          await load()
        } catch (reason) {
          message.error((reason as Error).message)
        }
      },
    })
  }

  const columns: TableProps<Subscription>['columns'] = [
    {
      title: '订阅',
      dataIndex: 'name',
      key: 'name',
      render: (name: string, record) => (
        <Space direction="vertical" size={2}>
          <Text strong>{name}</Text>
          <Text type="secondary">{record.schedule}</Text>
        </Space>
      ),
    },
    {
      title: '状态',
      dataIndex: 'enabled',
      key: 'enabled',
      render: (enabled: boolean) => (
        <Tag color={enabled ? 'success' : 'default'}>{enabled ? '已配置' : '未启用'}</Tag>
      ),
    },
    { title: '网盘目录', dataIndex: 'path', key: 'path', ellipsis: true },
    { title: '已记录', dataIndex: 'records', key: 'records', width: 100 },
    { title: '已完成', dataIndex: 'completed', key: 'completed', width: 100 },
    {
      title: '完成率',
      key: 'progress',
      width: 130,
      render: (_, record) => (
        <Progress
          percent={record.records ? Math.round((record.completed / record.records) * 100) : 0}
          size="small"
        />
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 120,
      render: (_, record) => {
        const active = running.includes(record.id)
        return (
          <Button
            size="small"
            type="primary"
            ghost
            icon={<PlayCircleOutlined />}
            disabled={!record.enabled}
            loading={active}
            onClick={() => confirmRun(record)}
          >
            {active ? '运行中' : '立即运行'}
          </Button>
        )
      },
    },
  ]

  return (
    <div className="page-stack">
      <div className="page-title-row">
        <div>
          <Title level={3}>订阅状态</Title>
          <Text type="secondary">支持立即触发现有订阅，禁止同一来源重复运行</Text>
        </div>
      </div>
      {error && <Alert type="error" showIcon message={error} />}
      <div className="subscription-rules">
        {ruleCards.map((rule) => (
          <Card key={rule.title} className="console-card subscription-rule" size="small">
            <Text strong>{rule.title}</Text>
            <Text type="secondary">{rule.content}</Text>
          </Card>
        ))}
      </div>
      <Card className="console-card">
        <Table
          className="data-table"
          rowKey="id"
          loading={loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          scroll={{ x: 980 }}
        />
      </Card>
      <Card className="console-card" title="近期后台操作">
        {operations.length ? (
          <Space direction="vertical" className="operation-list">
            {operations.map((operation) => (
              <div className="operation-item" key={operation.id}>
                <Tag
                  color={
                    operation.state === 'completed'
                      ? 'success'
                      : operation.state === 'failed'
                        ? 'error'
                        : 'processing'
                  }
                >
                  {operation.state === 'completed'
                    ? '已完成'
                    : operation.state === 'failed'
                      ? '失败'
                      : '运行中'}
                </Tag>
                <Text strong>{operation.source_id}</Text>
                <Text type="secondary">{operation.message}</Text>
                <Text type="secondary">{formatShanghaiDateTime(operation.updated_at)}</Text>
              </div>
            ))}
          </Space>
        ) : (
          <Text type="secondary">尚未通过 Web 触发后台任务</Text>
        )}
      </Card>
    </div>
  )
}
