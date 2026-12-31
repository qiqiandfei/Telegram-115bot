import { useCallback, useEffect, useState } from 'react'
import {
  CloudUploadOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  FolderOpenOutlined,
  PlusOutlined,
  SearchOutlined,
  SendOutlined,
  ShareAltOutlined,
  SyncOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd'
import type { TableProps } from 'antd'
import {
  applySeriesOrganize,
  createMediaVaultItem,
  deleteMediaVaultEntry,
  deleteMediaVaultItem,
  getMediaShareText,
  getMediaVault,
  getMediaVaultFilters,
  getPendingSeriesReviews,
  getQuickOfflineCategories,
  previewSeriesOrganize,
  refreshMediaVaultTmdb,
  sendMediaShareToTelegram,
  submitQuickOffline,
  updateMediaVaultNote,
} from '../api'
import type {
  MediaVaultEntry,
  MediaVaultItem,
  QuickOfflineCategory,
  SeriesPendingReview,
  SeriesPlanFile,
} from '../api'

const { Title, Text } = Typography
const { TextArea } = Input

export default function MediaVault() {
  const [mediaType, setMediaType] = useState<'all' | 'movie' | 'series'>('all')
  const [categoryName, setCategoryName] = useState('')
  const [year, setYear] = useState('')
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [items, setItems] = useState<MediaVaultEntry[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [filters, setFilters] = useState<{ categories: string[]; years: string[] }>({
    categories: [],
    years: [],
  })
  const [selectedIds, setSelectedIds] = useState<number[]>([])

  // Note editing modal
  const [editingNote, setEditingNote] = useState<{ id: number; title: string; note: string } | null>(null)
  const [savingNote, setSavingNote] = useState(false)
  const [refreshingId, setRefreshingId] = useState<number | null>(null)

  // Quick offline submit modal
  const [quickOpen, setQuickOpen] = useState(false)
  const [categories, setCategories] = useState<QuickOfflineCategory[]>([])
  const [quickLinks, setQuickLinks] = useState('')
  const [quickPath, setQuickPath] = useState('')
  const [quickType, setQuickType] = useState<'movie' | 'series'>('movie')
  const [quickSeason, setQuickSeason] = useState<number | null>(1)
  const [quickTitle, setQuickTitle] = useState('')
  const [quickSubmitting, setQuickSubmitting] = useState(false)

  // Manual record modal
  const [addOpen, setAddOpen] = useState(false)
  const [addForm, setAddForm] = useState({
    media_type: 'movie' as 'movie' | 'series',
    title: '',
    download_url: '',
    year: '',
    category_name: '',
    season: null as number | null,
    episode_label: '',
    quality: '',
    size: '',
  })
  const [adding, setAdding] = useState(false)

  // Series organizer drawer
  const [orgOpen, setOrgOpen] = useState(false)
  const [pendingReviews, setPendingReviews] = useState<SeriesPendingReview[]>([])
  const [orgTaskId, setOrgTaskId] = useState<string | null>(null)
  const [orgSourcePath, setOrgSourcePath] = useState('')
  const [orgSavePath, setOrgSavePath] = useState('')
  const [orgSeriesName, setOrgSeriesName] = useState('')
  const [orgSeason, setOrgSeason] = useState(1)
  const [orgDownloadUrl, setOrgDownloadUrl] = useState('')
  const [orgFiles, setOrgFiles] = useState<SeriesPlanFile[]>([])
  const [orgSeasonPath, setOrgSeasonPath] = useState('')
  const [orgLoading, setOrgLoading] = useState(false)
  const [orgApplying, setOrgApplying] = useState(false)

  const loadData = useCallback(() => {
    setLoading(true)
    getMediaVault({
      page,
      page_size: pageSize,
      media_type: mediaType,
      category_name: categoryName,
      year,
      keyword,
    })
      .then((res) => {
        setItems(res.items)
        setTotal(res.total)
      })
      .catch((err: Error) => message.error(err.message))
      .finally(() => setLoading(false))
  }, [page, pageSize, mediaType, categoryName, year, keyword])

  useEffect(() => {
    loadData()
  }, [loadData])

  useEffect(() => {
    getMediaVaultFilters()
      .then(setFilters)
      .catch(() => {})
    getQuickOfflineCategories()
      .then((res) => {
        setCategories(res.items)
        if (res.items.length > 0) {
          setQuickPath(res.items[0].path)
          setQuickType(res.items[0].media_type)
        }
      })
      .catch(() => {})
  }, [])

  async function copyShare(ids: number[]) {
    try {
      const res = await getMediaShareText(ids)
      await navigator.clipboard.writeText(res.text)
      message.success(`已复制 ${ids.length} 部影视分享清单到剪贴板`)
    } catch (err) {
      message.error((err as Error).message)
    }
  }

  async function sendShareTG(ids: number[]) {
    try {
      await sendMediaShareToTelegram(ids)
      message.success(`已推送 ${ids.length} 部影视分享清单到 Telegram`)
    } catch (err) {
      message.error((err as Error).message)
    }
  }

  async function handleSaveNote() {
    if (!editingNote) return
    setSavingNote(true)
    try {
      await updateMediaVaultNote(editingNote.id, editingNote.note)
      message.success('备注已更新')
      setEditingNote(null)
      loadData()
    } catch (err) {
      message.error((err as Error).message)
    } finally {
      setSavingNote(false)
    }
  }

  async function handleQuickSubmit() {
    const lines = quickLinks
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
    if (!lines.length || !quickPath) {
      message.warning('请输入链接并选择保存目录')
      return
    }
    setQuickSubmitting(true)
    try {
      const res = await submitQuickOffline({
        links: lines,
        save_path: quickPath,
        media_type: quickType,
        season: quickType === 'series' ? quickSeason : null,
        title: quickTitle.trim(),
      })
      message.success(
        `已提交 ${res.submitted} 条离线任务${res.invalid.length ? `，忽略 ${res.invalid.length} 条无效链接` : ''}`,
      )
      setQuickOpen(false)
      setQuickLinks('')
      setQuickTitle('')
      loadData()
    } catch (err) {
      message.error((err as Error).message)
    } finally {
      setQuickSubmitting(false)
    }
  }

  async function handleManualAdd() {
    if (!addForm.title.trim() || !addForm.download_url.trim()) {
      message.warning('请填写标题和资源链接')
      return
    }
    setAdding(true)
    try {
      await createMediaVaultItem({
        ...addForm,
        title: addForm.title.trim(),
        download_url: addForm.download_url.trim(),
      })
      message.success('已收录到光影典藏')
      setAddOpen(false)
      setAddForm({
        media_type: 'movie',
        title: '',
        download_url: '',
        year: '',
        category_name: '',
        season: null,
        episode_label: '',
        quality: '',
        size: '',
      })
      loadData()
    } catch (err) {
      message.error((err as Error).message)
    } finally {
      setAdding(false)
    }
  }

  async function openOrganizer() {
    setOrgOpen(true)
    try {
      const res = await getPendingSeriesReviews()
      setPendingReviews(res.items)
    } catch {
      setPendingReviews([])
    }
  }

  function loadPendingReview(review: SeriesPendingReview) {
    setOrgTaskId(review.task_id)
    setOrgSourcePath(review.source_path)
    setOrgSavePath(review.save_path)
    setOrgSeriesName(review.series_name)
    setOrgSeason(review.season)
    setOrgDownloadUrl(review.link)
    setOrgFiles(review.files)
    setOrgSeasonPath(`${review.save_path.replace(/\/$/, '')}/${review.series_name}/Season ${review.season}`)
  }

  async function handlePreviewOrganize(useCurrentOverrides = false) {
    if (!orgSourcePath.trim() || !orgSavePath.trim()) {
      message.warning('请填写源目录与保存目录')
      return
    }
    setOrgLoading(true)
    try {
      const res = await previewSeriesOrganize({
        source_path: orgSourcePath.trim(),
        save_path: orgSavePath.trim(),
        series_name: orgSeriesName.trim(),
        season: orgSeason,
        episode_overrides: useCurrentOverrides && orgFiles.length ? orgFiles.map((f) => f.episode) : undefined,
        filenames: useCurrentOverrides && orgFiles.length ? orgFiles.map((f) => f.source_name) : undefined,
      })
      setOrgSeriesName(res.series_name)
      setOrgSeason(res.season)
      setOrgSeasonPath(res.season_path)
      setOrgFiles(res.files)
    } catch (err) {
      message.error((err as Error).message)
    } finally {
      setOrgLoading(false)
    }
  }

  async function handleApplyOrganize() {
    if (!orgFiles.length) {
      message.warning('请先预览剧集文件列表')
      return
    }
    setOrgApplying(true)
    try {
      const res = await applySeriesOrganize({
        source_path: orgSourcePath.trim(),
        save_path: orgSavePath.trim(),
        series_name: orgSeriesName.trim(),
        season: orgSeason,
        files: orgFiles.map((f) => f.source_name),
        episodes: orgFiles.map((f) => f.episode),
        task_id: orgTaskId,
        download_url: orgDownloadUrl,
      })
      message.success(
        `整理完成：移动 ${res.created.length} 集，生成 ${res.strm_written} 个 STRM`,
      )
      setOrgOpen(false)
      setOrgFiles([])
      setOrgTaskId(null)
      loadData()
    } catch (err) {
      message.error((err as Error).message)
    } finally {
      setOrgApplying(false)
    }
  }

  const columns: TableProps<MediaVaultEntry>['columns'] = [
    {
      title: '影视作品',
      key: 'title',
      render: (_, record) => (
        <Space align="start" size={12}>
          {record.poster_url ? (
            <img
              src={record.poster_url.replace('/t/p/w500/', '/t/p/w185/')}
              alt={record.title}
              loading="lazy"
              decoding="async"
              style={{ width: 54, height: 78, objectFit: 'cover', borderRadius: 6, flexShrink: 0 }}
            />
          ) : null}
          <div style={{ minWidth: 0 }}>
            <Space size={6} wrap>
              <Tag color={record.media_type === 'series' ? 'blue' : 'purple'}>
                {record.media_type === 'series' ? '剧集' : '电影'}
              </Tag>
              <Text strong style={{ fontSize: 14 }}>{record.title}</Text>
              {(record.release_date || record.year) && (
                <Text type="secondary">({record.year || record.release_date.slice(0, 4)})</Text>
              )}
              {record.rating > 0 && <Tag color="gold">⭐ {record.rating}</Tag>}
              {record.country && <Tag color="geekblue">{record.country}</Tag>}
              {record.genres &&
                record.genres
                  .split('/')
                  .map((g) => g.trim())
                  .filter(Boolean)
                  .slice(0, 3)
                  .map((genre) => <Tag key={genre}>{genre}</Tag>)}
            </Space>
            {record.actors && (
              <div style={{ marginTop: 4 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  主演：{record.actors}
                </Text>
              </div>
            )}
            {record.overview && (
              <div
                style={{
                  marginTop: 4,
                  fontSize: 12,
                  color: 'var(--ant-color-text-secondary)',
                  display: '-webkit-box',
                  WebkitLineClamp: 2,
                  WebkitBoxOrient: 'vertical',
                  overflow: 'hidden',
                  maxWidth: 640,
                }}
                title={record.overview}
              >
                {record.overview}
              </div>
            )}
            {record.note && (
              <div style={{ marginTop: 4 }}>
                <Tag color="cyan">备注：{record.note}</Tag>
              </div>
            )}
          </div>
        </Space>
      ),
    },
    {
      title: '分类',
      dataIndex: 'category_name',
      key: 'category_name',
      width: 110,
      render: (val: string) => (val ? <Tag>{val}</Tag> : '-'),
    },
    {
      title: '资源数',
      dataIndex: 'item_count',
      key: 'item_count',
      width: 80,
      render: (count: number) => <Tag color="green">{count} 条</Tag>,
    },
    {
      title: '最近入库',
      dataIndex: 'last_downloaded_at',
      key: 'last_downloaded_at',
      width: 158,
    },
    {
      title: '操作',
      key: 'actions',
      width: 245,
      render: (_, record) => (
        <Space size={4} wrap>
          <Button
            size="small"
            icon={<CopyOutlined />}
            onClick={() => copyShare([record.id])}
          >
            分享
          </Button>
          <Button
            size="small"
            icon={<SyncOutlined spin={refreshingId === record.id} />}
            loading={refreshingId === record.id}
            title="从 TMDB 补全海报/主演/国家/简介"
            onClick={async () => {
              setRefreshingId(record.id)
              try {
                await refreshMediaVaultTmdb(record.id)
                message.success('已从 TMDB 刷新影视信息')
                loadData()
              } catch (err) {
                message.error((err as Error).message)
              } finally {
                setRefreshingId(null)
              }
            }}
          >
            TMDB
          </Button>
          <Button
            size="small"
            icon={<EditOutlined />}
            onClick={() =>
              setEditingNote({ id: record.id, title: record.title, note: record.note || '' })
            }
          >
            备注
          </Button>
          <Popconfirm
            title="删除这部影视及其所有历史链接？"
            onConfirm={async () => {
              await deleteMediaVaultEntry(record.id)
              message.success('已删除')
              loadData()
            }}
          >
            <Button size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <div className="page-stack">
      <div className="page-title-row">
        <div>
          <Title level={3}>光影典藏</Title>
          <Text type="secondary">
            自动沉淀下载过的电影与剧集（按作品聚合、按季收录链接），方便一键分享给朋友
          </Text>
        </div>
        <Space wrap>
          <Button type="primary" icon={<CloudUploadOutlined />} onClick={() => setQuickOpen(true)}>
            快速离线
          </Button>
          <Button icon={<FolderOpenOutlined />} onClick={openOrganizer}>
            整理校对
          </Button>
          <Button icon={<PlusOutlined />} onClick={() => setAddOpen(true)}>
            手动收录
          </Button>
        </Space>
      </div>

      <Card className="console-card" size="small">
        <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space wrap>
            <Segmented
              value={mediaType}
              onChange={(val) => {
                setMediaType(val as 'all' | 'movie' | 'series')
                setPage(1)
              }}
              options={[
                { value: 'all', label: '全部' },
                { value: 'movie', label: '电影' },
                { value: 'series', label: '剧集' },
              ]}
            />
            <Select
              allowClear
              placeholder="全部分类"
              style={{ width: 140 }}
              value={categoryName || undefined}
              onChange={(val) => {
                setCategoryName(val ?? '')
                setPage(1)
              }}
              options={filters.categories.map((c) => ({ value: c, label: c }))}
            />
            <Select
              allowClear
              placeholder="全部年份"
              style={{ width: 115 }}
              value={year || undefined}
              onChange={(val) => {
                setYear(val ?? '')
                setPage(1)
              }}
              options={filters.years.map((y) => ({ value: y, label: y }))}
            />
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="搜索片名 / 主演 / 国家 / 备注"
              style={{ width: 250 }}
              value={keyword}
              onChange={(e) => {
                setKeyword(e.target.value)
                setPage(1)
              }}
            />
          </Space>
          <Space wrap>
            <Button
              disabled={selectedIds.length === 0}
              icon={<ShareAltOutlined />}
              onClick={() => copyShare(selectedIds)}
            >
              复制已选分享 ({selectedIds.length})
            </Button>
            <Button
              disabled={selectedIds.length === 0}
              icon={<SendOutlined />}
              onClick={() => sendShareTG(selectedIds)}
            >
              推送到 TG
            </Button>
          </Space>
        </Space>
      </Card>

      <Card className="console-card">
        <Table
          className="data-table"
          rowKey="id"
          loading={loading}
          columns={columns}
          dataSource={items}
          rowSelection={{
            selectedRowKeys: selectedIds,
            onChange: (keys) => setSelectedIds(keys as number[]),
          }}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            onChange: (nextPage, nextSize) => {
              setPage(nextPage)
              setPageSize(nextSize)
            },
          }}
          expandable={{
            expandedRowRender: (record) => (
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
                {(record.overview || record.save_path || record.release_date || record.original_title) && (
                  <Card size="small">
                    <Space direction="vertical" size={4} style={{ width: '100%' }}>
                      <Space wrap size={12}>
                        {record.original_title && record.original_title !== record.title && (
                          <Text type="secondary">原名：{record.original_title}</Text>
                        )}
                        {record.release_date && (
                          <Text type="secondary">上映日期：{record.release_date}</Text>
                        )}
                        {record.country && <Text type="secondary">国家/地区：{record.country}</Text>}
                        {record.save_path && (
                          <Text type="secondary">
                            115 路径：<Text code>{record.save_path}</Text>
                          </Text>
                        )}
                      </Space>
                      {record.actors && (
                        <Text type="secondary">主演：{record.actors}</Text>
                      )}
                      {record.overview && <Text>{record.overview}</Text>}
                    </Space>
                  </Card>
                )}
                {record.items.length ? (
                  <Table<MediaVaultItem>
                    size="small"
                    rowKey="id"
                    pagination={false}
                    dataSource={record.items}
                    columns={[
                      {
                        title: '版本 / 季集',
                        key: 'meta',
                        width: 190,
                        render: (_, item) => (
                          <Space size={4} wrap>
                            {item.season !== null && <Tag color="blue">S{String(item.season).padStart(2, '0')}</Tag>}
                            {item.episode_label && <Tag>{item.episode_label}</Tag>}
                            {item.quality && <Tag color="geekblue">{item.quality}</Tag>}
                            {item.size && <Text type="secondary">{item.size}</Text>}
                          </Space>
                        ),
                      },
                      {
                        title: '资源链接',
                        dataIndex: 'download_url',
                        key: 'download_url',
                        ellipsis: true,
                        render: (url: string) => <Text code>{url}</Text>,
                      },
                      {
                        title: '入库时间',
                        dataIndex: 'downloaded_at',
                        key: 'downloaded_at',
                        width: 160,
                      },
                      {
                        title: '操作',
                        key: 'op',
                        width: 110,
                        render: (_, item) => (
                          <Space size={4}>
                            <Button
                              size="small"
                              icon={<CopyOutlined />}
                              onClick={async () => {
                                await navigator.clipboard.writeText(item.download_url)
                                message.success('链接已复制')
                              }}
                            />
                            <Popconfirm
                              title="删除这条资源链接？"
                              onConfirm={async () => {
                                await deleteMediaVaultItem(item.id)
                                message.success('已删除链接')
                                loadData()
                              }}
                            >
                              <Button size="small" danger icon={<DeleteOutlined />} />
                            </Popconfirm>
                          </Space>
                        ),
                      },
                    ]}
                  />
                ) : (
                  <Empty description="暂无关联资源链接" />
                )}
              </Space>
            ),
          }}
        />
      </Card>

      {/* 备注编辑弹窗 */}
      <Modal
        open={Boolean(editingNote)}
        title={`编辑备注：${editingNote?.title ?? ''}`}
        onCancel={() => setEditingNote(null)}
        onOk={handleSaveNote}
        confirmLoading={savingNote}
      >
        <Input
          placeholder="例如：强烈推荐 / 4K 杜比视界 / 已看"
          value={editingNote?.note ?? ''}
          onChange={(e) =>
            setEditingNote((prev) => (prev ? { ...prev, note: e.target.value } : null))
          }
          onPressEnter={handleSaveNote}
        />
      </Modal>

      {/* 快速投递离线弹窗 */}
      <Modal
        open={quickOpen}
        title="快速投递离线任务"
        width={620}
        onCancel={() => setQuickOpen(false)}
        onOk={handleQuickSubmit}
        confirmLoading={quickSubmitting}
        okText="提交到 115"
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Alert
            type="info"
            showIcon
            message="填写片名/剧名后，单条链接将全自动完成：离线 → 清理 → 重命名/整理 → 生成 STRM → Emby 扫库 → 收录光影典藏，并仅向 TG 发送最终完成通知（不再弹出重命名确认）。"
          />
          <Space wrap style={{ width: '100%' }}>
            <Select
              style={{ width: 260 }}
              placeholder="选择保存目录"
              value={quickPath || undefined}
              onChange={(val) => {
                setQuickPath(val)
                const found = categories.find((c) => c.path === val)
                if (found) setQuickType(found.media_type)
              }}
              options={categories.map((c) => ({
                value: c.path,
                label: `[${c.group}] ${c.name} (${c.path})`,
              }))}
            />
            <Segmented
              value={quickType}
              onChange={(v) => setQuickType(v as 'movie' | 'series')}
              options={[
                { value: 'movie', label: '电影' },
                { value: 'series', label: '剧集' },
              ]}
            />
            {quickType === 'series' && (
              <InputNumber
                min={1}
                max={99}
                value={quickSeason}
                onChange={setQuickSeason}
                addonBefore="第"
                addonAfter="季"
                style={{ width: 120 }}
              />
            )}
          </Space>
          <Input
            placeholder="可选：填写片名/剧名（填写后会同步记入光影典藏）"
            value={quickTitle}
            onChange={(e) => setQuickTitle(e.target.value)}
          />
          <TextArea
            rows={5}
            placeholder="每行粘贴一条 magnet: / ed2k:// / 115 分享链接"
            value={quickLinks}
            onChange={(e) => setQuickLinks(e.target.value)}
          />
        </Space>
      </Modal>

      {/* 手动收录弹窗 */}
      <Modal
        open={addOpen}
        title="手动收录电影 / 剧集"
        width={560}
        onCancel={() => setAddOpen(false)}
        onOk={handleManualAdd}
        confirmLoading={adding}
      >
        <Space direction="vertical" size={10} style={{ width: '100%' }}>
          <Space wrap>
            <Segmented
              value={addForm.media_type}
              onChange={(v) => setAddForm((f) => ({ ...f, media_type: v as 'movie' | 'series' }))}
              options={[
                { value: 'movie', label: '电影' },
                { value: 'series', label: '剧集' },
              ]}
            />
            <Input
              placeholder="年份（如 2025）"
              style={{ width: 130 }}
              value={addForm.year}
              onChange={(e) => setAddForm((f) => ({ ...f, year: e.target.value }))}
            />
            <Input
              placeholder="分类（如 外语电影/美剧）"
              style={{ width: 180 }}
              value={addForm.category_name}
              onChange={(e) => setAddForm((f) => ({ ...f, category_name: e.target.value }))}
            />
          </Space>
          <Input
            placeholder="影视标题（必填）"
            value={addForm.title}
            onChange={(e) => setAddForm((f) => ({ ...f, title: e.target.value }))}
          />
          <TextArea
            rows={3}
            placeholder="资源链接 magnet / ed2k / 115 分享链接（必填）"
            value={addForm.download_url}
            onChange={(e) => setAddForm((f) => ({ ...f, download_url: e.target.value }))}
          />
          <Space wrap>
            {addForm.media_type === 'series' && (
              <InputNumber
                min={1}
                max={99}
                placeholder="季号"
                value={addForm.season}
                onChange={(v) => setAddForm((f) => ({ ...f, season: v }))}
                addonBefore="S"
                style={{ width: 110 }}
              />
            )}
            <Input
              placeholder="集数说明（如 全集 / E01-E08）"
              style={{ width: 180 }}
              value={addForm.episode_label}
              onChange={(e) => setAddForm((f) => ({ ...f, episode_label: e.target.value }))}
            />
            <Input
              placeholder="画质（如 4K HDR）"
              style={{ width: 130 }}
              value={addForm.quality}
              onChange={(e) => setAddForm((f) => ({ ...f, quality: e.target.value }))}
            />
            <Input
              placeholder="大小（如 24GB）"
              style={{ width: 110 }}
              value={addForm.size}
              onChange={(e) => setAddForm((f) => ({ ...f, size: e.target.value }))}
            />
          </Space>
        </Space>
      </Modal>

      {/* 剧集整理 Web 校对抽屉 */}
      <Drawer
        open={orgOpen}
        title="剧集整理 Web 校对台"
        width={820}
        onClose={() => setOrgOpen(false)}
        extra={
          <Button
            type="primary"
            disabled={!orgFiles.length}
            loading={orgApplying}
            onClick={handleApplyOrganize}
          >
            确认执行整理并生成 STRM
          </Button>
        }
      >
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          {pendingReviews.length > 0 && (
            <Card size="small" title={`待确认的 TG 剧集任务 (${pendingReviews.length})`}>
              <Space wrap>
                {pendingReviews.map((review) => (
                  <Button
                    key={review.task_id}
                    type={orgTaskId === review.task_id ? 'primary' : 'default'}
                    onClick={() => loadPendingReview(review)}
                  >
                    {review.series_name} S{String(review.season).padStart(2, '0')} ({review.files.length} 集)
                  </Button>
                ))}
              </Space>
            </Card>
          )}

          <Card size="small" title="目录与剧集信息">
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Input
                addonBefore="115 源目录"
                placeholder="/影视/剧集/美剧/下载后的原文件夹"
                value={orgSourcePath}
                onChange={(e) => setOrgSourcePath(e.target.value)}
              />
              <Input
                addonBefore="目标根目录"
                placeholder="/影视/剧集/美剧"
                value={orgSavePath}
                onChange={(e) => setOrgSavePath(e.target.value)}
              />
              <Space wrap>
                <Input
                  addonBefore="剧名"
                  style={{ width: 280 }}
                  placeholder="留空则自动推断"
                  value={orgSeriesName}
                  onChange={(e) => setOrgSeriesName(e.target.value)}
                />
                <InputNumber
                  min={1}
                  max={99}
                  value={orgSeason}
                  onChange={(v) => setOrgSeason(v ?? 1)}
                  addonBefore="Season"
                  style={{ width: 130 }}
                />
                <Button loading={orgLoading} onClick={() => handlePreviewOrganize(false)}>
                  扫描并预览
                </Button>
                {orgFiles.length > 0 && (
                  <Button loading={orgLoading} onClick={() => handlePreviewOrganize(true)}>
                    按修改后的集号刷新目标名
                  </Button>
                )}
              </Space>
              {orgSeasonPath && (
                <Text type="secondary">
                  目标季目录：<Text code>{orgSeasonPath}</Text>
                </Text>
              )}
            </Space>
          </Card>

          {orgFiles.length > 0 ? (
            <Table<SeriesPlanFile>
              size="small"
              rowKey="source_name"
              pagination={false}
              dataSource={orgFiles}
              columns={[
                {
                  title: '原视频文件',
                  dataIndex: 'source_name',
                  key: 'source_name',
                  ellipsis: true,
                },
                {
                  title: '集号（可改，如 1 或 1-2）',
                  dataIndex: 'episode',
                  key: 'episode',
                  width: 155,
                  render: (val: string, _, idx) => (
                    <Input
                      size="small"
                      value={val}
                      onChange={(e) => {
                        const next = [...orgFiles]
                        next[idx] = { ...next[idx], episode: e.target.value }
                        setOrgFiles(next)
                      }}
                    />
                  ),
                },
                {
                  title: '目标文件名',
                  dataIndex: 'target_name',
                  key: 'target_name',
                  ellipsis: true,
                  render: (val: string) => <Text code>{val}</Text>,
                },
              ]}
            />
          ) : (
            <Empty description="选择待确认的 TG 任务，或填写 115 目录后点击「扫描并预览」" />
          )}
        </Space>
      </Drawer>
    </div>
  )
}
