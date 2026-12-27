import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  DownloadOutlined,
  SendOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  Typography,
  message,
} from 'antd'
import type { TableProps } from 'antd'
import {
  getSehuaData,
  getSehuaFilterOptions,
  sehuaExportUrl,
  sendSehuaExportToTelegram,
} from '../api'
import type { SehuaDataItem, SehuaDataList, SehuaFilters } from '../api'

const { Title, Text } = Typography
const { RangePicker } = DatePicker
const EMPTY_FILTERS: SehuaFilters = {
  section_name: '',
  movie_type: '',
  title: '',
  date_from: '',
  date_to: '',
}

export default function SehuaVault() {
  const [data, setData] = useState<SehuaDataList | null>(null)
  const [sections, setSections] = useState<string[]>([])
  const [movieTypes, setMovieTypes] = useState<string[]>([])
  const [filters, setFilters] = useState<SehuaFilters>(EMPTY_FILTERS)
  const [pageSize, setPageSize] = useState(20)
  const [page, setPage] = useState(1)
  const [cursorHistory, setCursorHistory] = useState<number[]>([])
  const [titleInput, setTitleInput] = useState('')
  const [jumpPage, setJumpPage] = useState<number | null>(1)
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [rangePickerKey, setRangePickerKey] = useState(0)

  const cursor = cursorHistory.at(-1) ?? null
  const loadData = useCallback(async () => {
    setLoading(true)
    try {
      setData(await getSehuaData(pageSize, page, cursor, filters))
      setError('')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setLoading(false)
    }
  }, [pageSize, page, cursor, filters])

  useEffect(() => {
    const timeout = window.setTimeout(() => {
      if (titleInput !== filters.title) {
        setPage(1)
        setCursorHistory([])
        setFilters((current) => ({ ...current, title: titleInput }))
      }
    }, 300)
    return () => window.clearTimeout(timeout)
  }, [titleInput, filters.title])

  useEffect(() => {
    getSehuaFilterOptions()
      .then((options) => {
        setSections(options.sections)
        setMovieTypes(options.movie_types)
      })
      .catch((reason: Error) => setError(reason.message))
  }, [])

  useEffect(() => {
    queueMicrotask(() => void loadData())
  }, [loadData])

  function updateFilter(key: keyof SehuaFilters, value: string) {
    setPage(1)
    setCursorHistory([])
    setFilters((current) => ({ ...current, [key]: value }))
  }

  function downloadTxt() {
    const link = document.createElement('a')
    link.href = sehuaExportUrl(filters)
    link.style.display = 'none'
    document.body.append(link)
    link.click()
    link.remove()
  }

  async function sendToTelegram() {
    setSending(true)
    try {
      const result = await sendSehuaExportToTelegram(filters)
      message.success(`已发送到 Telegram：${result.filename}`)
    } catch (reason) {
      message.error((reason as Error).message)
    } finally {
      setSending(false)
    }
  }

  const columns = useMemo<TableProps<SehuaDataItem>['columns']>(() => [
    {
      title: '序号',
      key: 'sequence',
      width: 70,
      render: (_value, _record, index) => (page - 1) * pageSize + index + 1,
    },
    {
      title: '板块',
      dataIndex: 'section_name',
      key: 'section_name',
      width: 170,
      ellipsis: true,
    },
    {
      title: '标题',
      dataIndex: 'title',
      key: 'title',
      width: 380,
      ellipsis: true,
      render: (title: string | null, record) => {
        const displayTitle = title || '未命名资源'
        return record.pub_url ? (
          <a
            className="task-source-link"
            href={record.pub_url}
            target="_blank"
            rel="noopener noreferrer"
          >
            <Text ellipsis={{ tooltip: displayTitle }}>{displayTitle}</Text>
          </a>
        ) : (
          <Text ellipsis={{ tooltip: displayTitle }}>{displayTitle}</Text>
        )
      },
    },
    {
      title: '类型',
      dataIndex: 'movie_type',
      key: 'movie_type',
      width: 100,
    },
    {
      title: '大小',
      dataIndex: 'size',
      key: 'size',
      width: 100,
    },
    {
      title: '发布日期',
      dataIndex: 'publish_date',
      key: 'publish_date',
      width: 150,
      render: (value: string | null) => value || '-',
    },
  ], [page, pageSize])

  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / pageSize))

  function jumpTo(target: number) {
    const nextPage = Math.min(Math.max(Math.trunc(target), 1), totalPages)
    if (nextPage === page) return
    setPage(nextPage)
    setCursorHistory([])
  }

  return (
    <div className="page-stack">
      <div className="page-title-row">
        <div>
          <Title level={3}>花堂影志</Title>
          <Text type="secondary">阅览涩花数据，按条件高速筛选并批量导出磁力链接</Text>
        </div>
        <Space wrap>
          <Button icon={<DownloadOutlined />} onClick={downloadTxt}>
            下载 TXT
          </Button>
          <Button
            type="primary"
            icon={<SendOutlined />}
            loading={sending}
            onClick={() => void sendToTelegram()}
          >
            发送 Telegram
          </Button>
        </Space>
      </div>

      <Card>
        <Space className="sehua-filter-bar" wrap size={12}>
          <Select
            className="sehua-filter-select"
            allowClear
            showSearch
            placeholder="全部板块"
            value={filters.section_name || undefined}
            options={sections.map((value) => ({ label: value, value }))}
            onChange={(value) => updateFilter('section_name', value || '')}
          />
          <Input
            className="sehua-title-filter"
            allowClear
            placeholder="筛选标题"
            maxLength={200}
            value={titleInput}
            onChange={(event) => setTitleInput(event.target.value)}
          />
          <Select
            className="sehua-type-select"
            allowClear
            showSearch
            placeholder="全部类型"
            value={filters.movie_type || undefined}
            options={movieTypes.map((value) => ({ label: value, value }))}
            onChange={(value) => updateFilter('movie_type', value || '')}
          />
          <RangePicker
            key={rangePickerKey}
            allowEmpty={[true, true]}
            placeholder={['开始日期', '结束日期']}
            onChange={(_, values) => {
              setPage(1)
              setCursorHistory([])
              setFilters((current) => ({
                ...current,
                date_from: values[0] || '',
                date_to: values[1] || '',
              }))
            }}
          />
          <Button
            onClick={() => {
              setCursorHistory([])
              setPage(1)
              setFilters(EMPTY_FILTERS)
              setTitleInput('')
              setRangePickerKey((key) => key + 1)
            }}
          >
            重置
          </Button>
          <Text type="secondary">当前第 {page} 页</Text>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      <Card>
        <Table<SehuaDataItem>
          rowKey="id"
          size="middle"
          columns={columns}
          dataSource={data?.items ?? []}
          loading={loading}
          scroll={{ x: 900 }}
          pagination={false}
        />
        <div className="sehua-pagination">
          <Space>
            <Button
              disabled={page === 1 || loading}
              onClick={() => {
                setPage((current) => Math.max(1, current - 1))
                setCursorHistory((history) => history.slice(0, -1))
              }}
            >
              上一页
            </Button>
            <Button
              disabled={!data?.has_more || loading || data?.next_cursor == null}
              onClick={() => {
                if (data?.next_cursor != null) {
                  setCursorHistory((history) => [...history, data.next_cursor!])
                  setPage((current) => current + 1)
                }
              }}
            >
              下一页
            </Button>
          </Space>
          <Space>
            <Text type="secondary">每页</Text>
            <Select
              value={pageSize}
              options={[20, 50, 100].map((value) => ({ label: value, value }))}
              onChange={(value) => {
                setCursorHistory([])
                setPage(1)
                setPageSize(value)
              }}
            />
            <Text type="secondary">条</Text>
            <Text type="secondary">共 {data?.total ?? 0} 条 / {totalPages} 页</Text>
            <Space size={4}>
              <Text type="secondary">跳至</Text>
              <InputNumber
                min={1}
                max={totalPages}
                value={jumpPage ?? undefined}
                onChange={(value) => setJumpPage(value)}
                onPressEnter={() => jumpPage && jumpTo(jumpPage)}
                style={{ width: 76 }}
              />
              <Button
                size="small"
                disabled={!jumpPage || loading}
                onClick={() => jumpPage && jumpTo(jumpPage)}
              >
                确定
              </Button>
            </Space>
          </Space>
        </div>
      </Card>
    </div>
  )
}
