import { useEffect, useState } from 'react'
import { Alert, Card, Empty, InputNumber, Space, Table, Tag, Typography } from 'antd'
import type { TableProps } from 'antd'
import { getAuditLogs } from '../api'
import type { AuditItem } from '../api'
import { formatUtcDateTime } from '../utils/dateTime'

const { Title, Text } = Typography

const actionLabels: Record<string, string> = {
  'config.save': '保存配置',
  'task.retry': '重试任务',
  'task.ignore': '忽略任务',
  'subscription.run': '运行订阅',
}

export default function Audit() {
  const [items, setItems] = useState<AuditItem[]>([])
  const [limit, setLimit] = useState(100)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    queueMicrotask(() => {
      getAuditLogs(limit)
        .then((result) => {
          setItems(result.items)
          setError('')
        })
        .catch((reason: Error) => setError(reason.message))
        .finally(() => setLoading(false))
    })
  }, [limit])

  const columns: TableProps<AuditItem>['columns'] = [
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 175,
      render: formatUtcDateTime,
    },
    { title: '管理员', dataIndex: 'username', key: 'username', width: 120 },
    {
      title: '操作',
      dataIndex: 'action',
      key: 'action',
      width: 150,
      render: (action: string) => actionLabels[action] ?? action,
    },
    { title: '目标', dataIndex: 'target', key: 'target', ellipsis: true },
    {
      title: '结果',
      dataIndex: 'result',
      key: 'result',
      width: 100,
      render: (result: string) => (
        <Tag color={result === 'completed' ? 'success' : result === 'failed' ? 'error' : 'processing'}>
          {result === 'completed' ? '完成' : result === 'failed' ? '失败' : result}
        </Tag>
      ),
    },
  ]

  return (
    <div className="page-stack">
      <div className="page-title-row">
        <div>
          <Title level={3}>操作审计</Title>
          <Text type="secondary">记录 Web 发起的配置保存、任务处理和订阅运行</Text>
        </div>
        <Space>
          <Text type="secondary">显示</Text>
          <InputNumber
            min={10}
            max={500}
            step={50}
            value={limit}
            onChange={(value) => setLimit(value ?? 100)}
            addonAfter="条"
          />
        </Space>
      </div>
      {error && <Alert type="error" showIcon message={error} />}
      <Card className="console-card">
        {items.length || loading ? (
          <Table
            className="data-table"
            rowKey="id"
            loading={loading}
            columns={columns}
            dataSource={items}
            pagination={{ pageSize: 20, showSizeChanger: true }}
            scroll={{ x: 900 }}
            expandable={{
              expandedRowRender: (record) => (
                <pre className="audit-detail">{JSON.stringify(record.detail, null, 2)}</pre>
              ),
            }}
          />
        ) : (
          <Empty description="还没有 Web 操作记录" />
        )}
      </Card>
    </div>
  )
}
