import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Alert,
  Badge,
  Button,
  Card,
  Empty,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
} from 'antd'
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { getLogs } from '../api'
import { formatShanghaiDateTime } from '../utils/dateTime'

const { Title, Text } = Typography

interface LogsProps {
  initialLevel?: string
  initialKeyword?: string
}

export default function Logs({
  initialLevel = 'all',
  initialKeyword = '',
}: LogsProps) {
  const [level, setLevel] = useState(initialLevel)
  const [moduleFilter, setModuleFilter] = useState('all')
  const [keyword, setKeyword] = useState(initialKeyword)
  const [debouncedKeyword, setDebouncedKeyword] = useState(initialKeyword)
  const [limit, setLimit] = useState(300)
  const [lines, setLines] = useState<string[]>([])
  const [totalMatched, setTotalMatched] = useState(0)
  const [path, setPath] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [liveStream, setLiveStream] = useState(true)
  const [streamConnected, setStreamConnected] = useState(false)
  const [lastUpdated, setLastUpdated] = useState('')
  const [fileModifiedAt, setFileModifiedAt] = useState('')
  const [fileSize, setFileSize] = useState(0)
  const viewerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedKeyword(keyword.trim())
    }, 280)
    return () => window.clearTimeout(timer)
  }, [keyword])

  const loadLogs = useCallback(() => {
    getLogs(level, limit, debouncedKeyword, moduleFilter)
      .then((result) => {
        setLines(result.lines)
        setTotalMatched(result.total_matched ?? result.lines.length)
        setPath(result.path)
        setFileModifiedAt(result.modified_at ?? '')
        setFileSize(result.size)
        setLastUpdated(new Date().toLocaleTimeString())
        setError('')
      })
      .catch((reason: Error) => setError(reason.message))
      .finally(() => setLoading(false))
  }, [level, limit, debouncedKeyword, moduleFilter])

  useEffect(() => {
    queueMicrotask(loadLogs)
  }, [loadLogs])

  useEffect(() => {
    if (!liveStream) {
      setStreamConnected(false)
      return
    }
    const params = new URLSearchParams({
      level,
      module: moduleFilter,
    })
    if (debouncedKeyword) params.set('keyword', debouncedKeyword)

    const source = new EventSource(`/api/logs/stream?${params}`)
    source.addEventListener('ready', () => {
      setStreamConnected(true)
    })
    source.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data) as { lines?: string[]; size?: number }
        if (payload.lines && payload.lines.length > 0) {
          setLines((prev) => [...prev, ...payload.lines!].slice(-limit))
          setTotalMatched((prev) => prev + payload.lines!.length)
          if (typeof payload.size === 'number') setFileSize(payload.size)
          setLastUpdated(new Date().toLocaleTimeString())
        }
      } catch {
        // ignore malformed chunk
      }
    }
    source.onerror = () => {
      setStreamConnected(false)
    }
    return () => {
      source.close()
      setStreamConnected(false)
    }
  }, [liveStream, level, moduleFilter, debouncedKeyword, limit])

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
          <Text type="secondary">支持 SSE 实时流、模块/关键词过滤，并自动脱敏敏感信息</Text>
        </div>
        <Space wrap>
          <Space size={6}>
            <Badge
              status={liveStream ? (streamConnected ? 'processing' : 'warning') : 'default'}
              text={liveStream ? (streamConnected ? '实时流已连接' : '连接中') : '实时流已暂停'}
            />
            <Switch
              size="small"
              checked={liveStream}
              onChange={setLiveStream}
            />
          </Space>
          {lastUpdated && <Text type="secondary">{lastUpdated} 更新</Text>}
          <Button icon={<ReloadOutlined />} onClick={loadLogs}>
            刷新
          </Button>
        </Space>
      </div>

      <Card className="console-card" size="small">
        <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space wrap>
            <Select
              value={level}
              style={{ width: 150 }}
              onChange={setLevel}
              options={[
                { value: 'all', label: '全部级别' },
                { value: 'warn_error', label: '仅告警 (Warn+Error)' },
                { value: 'error', label: '仅 Error' },
                { value: 'warning', label: '仅 Warning' },
                { value: 'info', label: 'Info' },
                { value: 'debug', label: 'Debug' },
                { value: 'critical', label: 'Critical' },
              ]}
            />
            <Select
              value={moduleFilter}
              style={{ width: 130 }}
              onChange={setModuleFilter}
              options={[
                { value: 'all', label: '全部模块' },
                { value: 'sehua', label: '涩花' },
                { value: 'strm', label: 'STRM' },
                { value: 'offline', label: '离线任务' },
                { value: '115', label: '115 API' },
                { value: 'web', label: 'Web 控制台' },
              ]}
            />
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="按关键词搜索（如 File name too long）"
              style={{ width: 280 }}
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
            />
          </Space>
          <Space wrap>
            <InputNumber
              min={10}
              max={1000}
              step={50}
              value={limit}
              onChange={(value) => setLimit(value ?? 300)}
              addonAfter="行"
            />
            <Button
              size="small"
              onClick={() => {
                if (viewerRef.current) {
                  viewerRef.current.scrollTop = viewerRef.current.scrollHeight
                }
              }}
            >
              滚到底部
            </Button>
          </Space>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}
      <Card
        className="console-card log-card"
        loading={loading}
        title={
          <Space wrap>
            <Text code>{path || '日志路径'}</Text>
            {fileModifiedAt && (
              <Text type="secondary">
                文件更新 {formatShanghaiDateTime(fileModifiedAt)} · {fileSize.toLocaleString()} 字节 · 匹配 {totalMatched} 行
              </Text>
            )}
          </Space>
        }
      >
        {lines.length ? (
          <div className="log-viewer" ref={viewerRef}>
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
