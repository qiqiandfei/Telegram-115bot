import { useCallback, useEffect, useState } from 'react'
import { Alert, Card, Empty, InputNumber, Select, Space, Switch, Tag, Typography } from 'antd'
import { getLogs } from '../api'
import { formatShanghaiDateTime } from '../utils/dateTime'

const { Title, Text } = Typography

export default function Logs() {
  const [level, setLevel] = useState('all')
  const [limit, setLimit] = useState(300)
  const [lines, setLines] = useState<string[]>([])
  const [path, setPath] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [lastUpdated, setLastUpdated] = useState('')
  const [fileModifiedAt, setFileModifiedAt] = useState('')
  const [fileSize, setFileSize] = useState(0)

  const loadLogs = useCallback(() => {
    getLogs(level, limit)
      .then((result) => {
        setLines(result.lines)
        setPath(result.path)
        setFileModifiedAt(result.modified_at ?? '')
        setFileSize(result.size)
        setLastUpdated(new Date().toLocaleTimeString())
        setError('')
      })
      .catch((reason: Error) => setError(reason.message))
      .finally(() => setLoading(false))
  }, [level, limit])

  useEffect(() => {
    queueMicrotask(loadLogs)
    if (!autoRefresh) return
    const timer = window.setInterval(loadLogs, 3000)
    return () => window.clearInterval(timer)
  }, [level, limit, autoRefresh, loadLogs])

  function lineTag(line: string) {
    const upper = line.toUpperCase()
    if (upper.includes('CRITICAL')) return 'red'
    if (upper.includes('ERROR')) return 'error'
    if (upper.includes('WARNING') || upper.includes('WARN')) return 'warning'
    if (upper.includes('DEBUG')) return 'default'
    return 'processing'
  }

  return (
    <div className="page-stack logs-page">
      <div className="page-title-row">
        <div>
          <Title level={3}>运行日志</Title>
          <Text type="secondary">自动隐藏 Token、API Key 等敏感信息</Text>
        </div>
        <Space wrap>
          <Space size={4}>
            <Text type="secondary">自动刷新</Text>
            <Switch
              size="small"
              checked={autoRefresh}
              onChange={setAutoRefresh}
            />
          </Space>
          {lastUpdated && <Text type="secondary">{lastUpdated} 更新</Text>}
          <Select
            value={level}
            style={{ width: 130 }}
            onChange={setLevel}
            options={[
              { value: 'all', label: '全部级别' },
              { value: 'debug', label: 'Debug' },
              { value: 'info', label: 'Info' },
              { value: 'warning', label: 'Warning' },
              { value: 'error', label: 'Error' },
              { value: 'critical', label: 'Critical' },
            ]}
          />
          <InputNumber
            min={10}
            max={1000}
            step={50}
            value={limit}
            onChange={(value) => setLimit(value ?? 300)}
            addonAfter="行"
          />
        </Space>
      </div>
      {error && <Alert type="error" showIcon message={error} />}
      <Card
        className="console-card log-card"
        loading={loading}
        title={
          <Space wrap>
            <Text code>{path || '日志路径'}</Text>
            {fileModifiedAt && (
              <Text type="secondary">
                文件更新 {formatShanghaiDateTime(fileModifiedAt)} · {fileSize.toLocaleString()} 字节
              </Text>
            )}
          </Space>
        }
      >
        {lines.length ? (
          <div className="log-viewer">
            {lines.map((line, index) => (
              <div className="log-line" key={`${index}-${line.slice(0, 30)}`}>
                <Tag color={lineTag(line)} className="log-line-number">
                  {index + 1}
                </Tag>
                <span>{line}</span>
              </div>
            ))}
          </div>
        ) : (
          <Empty description="没有匹配的日志" />
        )}
      </Card>
    </div>
  )
}
