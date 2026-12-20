import React, { useEffect, useRef, useState } from 'react';
import AppSidebar from '@/components/AppSidebar';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/hooks/useAuth';
import { useToast } from '@/hooks/use-toast';
import {
  Database,
  Download,
  FileText,
  Layers,
  Menu,
  Play,
  RefreshCw,
  Upload,
  CheckCircle2,
  AlertCircle,
  Loader2,
} from 'lucide-react';

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';

interface PipelineStats {
  downloaded_pdfs: number;
  processed_documents: number;
  indexed_chunks: number;
}

interface PipelineStatus {
  status: 'idle' | 'running' | 'completed' | 'failed';
  stage: string;
  message: string;
  progress: number;
  error: string | null;
  logs: string[];
  stats: PipelineStats;
}

const SCOPES = [
  { label: 'Central Acts (All Active)', value: '69a0c1fb-7b22-4481-b16a-1dc59b5d02e6', query: '' },
  { label: 'Constitution of India', value: 'd5475e8d-1998-4ac8-8694-82f941074bb7', query: '' },
  { label: 'General Search (query="Act")', value: '', query: 'Act' },
];

const Pipeline: React.FC = () => {
  const { token } = useAuth();
  const { toast } = useToast();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [data, setData] = useState<PipelineStatus | null>(null);
  const [scopeIdx, setScopeIdx] = useState(0);
  const [limit, setLimit] = useState<number>(20);
  const [uploading, setUploading] = useState(false);
  const logEndRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const fetchStatus = async () => {
    if (!token) return;
    try {
      const res = await fetch(`${API_BASE_URL}/pipeline/status`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        const json: PipelineStatus = await res.json();
        setData(json);
      }
    } catch {
      // ignore transient poll errors
    }
  };

  useEffect(() => {
    fetchStatus();
  }, [token]);

  useEffect(() => {
    if (data?.status !== 'running') return;
    const id = setInterval(fetchStatus, 2000);
    return () => clearInterval(id);
  }, [data?.status, token]);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [data?.logs?.length]);

  const triggerStage = async (endpoint: string, body?: object) => {
    if (!token) return;
    try {
      const res = await fetch(`${API_BASE_URL}/pipeline/${endpoint}`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      const json = await res.json();
      if (!res.ok) {
        toast({ title: 'Pipeline Busy', description: json.detail || 'Failed to start stage', variant: 'destructive' });
        return;
      }
      setData(json.status);
      toast({ title: 'Pipeline Started', description: json.message });
    } catch {
      toast({ title: 'Error', description: 'Could not reach backend pipeline API.', variant: 'destructive' });
    }
  };

  const handleUploadPdf = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !token) return;
    setUploading(true);
    try {
      const form = new FormData();
      form.append('file', file);
      const res = await fetch(`${API_BASE_URL}/pipeline/upload`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      const json = await res.json();
      if (!res.ok) {
        toast({ title: 'Upload Failed', description: json.detail || 'Invalid file', variant: 'destructive' });
      } else {
        if (json.status) setData(json.status);
        toast({ title: 'PDF Uploaded & Indexing', description: `${json.filename} is being extracted, chunked, and indexed into ChromaDB.` });
      }
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const isRunning = data?.status === 'running';
  const selectedScope = SCOPES[scopeIdx];

  return (
    <div className="h-screen bg-background flex overflow-hidden">
      <div className="hidden md:block h-full">
        <AppSidebar />
      </div>

      <div
        className={`fixed inset-0 z-50 md:hidden transition-transform duration-300 ${sidebarOpen ? 'translate-x-0' : '-translate-x-full'}`}
        style={{ background: sidebarOpen ? 'rgba(0,0,0,0.5)' : 'transparent' }}
        onClick={() => setSidebarOpen(false)}
      >
        <div className="w-64 h-full bg-sidebar shadow-lg" onClick={(e) => e.stopPropagation()}>
          <AppSidebar />
        </div>
      </div>

      <button
        className="md:hidden fixed top-4 left-4 z-40 bg-sidebar-accent p-2 rounded-lg shadow-lg text-sidebar-foreground"
        onClick={() => setSidebarOpen(true)}
        aria-label="Open sidebar"
      >
        <Menu size={24} />
      </button>

      <div className="flex-1 overflow-y-auto p-4 sm:p-8 pl-14 md:pl-8">
        <div className="max-w-5xl mx-auto space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h1 className="text-2xl sm:text-3xl font-bold text-foreground">Knowledge Base Pipeline</h1>
              <p className="text-sm text-muted-foreground mt-1">
                Download Indian Law PDFs, run OCR &amp; cleaning, chunk &amp; embed into ChromaDB, and hot-reload Nyaya Sahayak.
              </p>
            </div>
            <Button variant="outline" size="sm" onClick={fetchStatus} className="gap-2">
              <RefreshCw className="w-4 h-4" /> Refresh
            </Button>
          </div>

          {/* Corpus Stats */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div className="p-4 rounded-xl border border-border bg-card flex items-center gap-4">
              <div className="p-3 rounded-lg bg-primary/10 text-primary">
                <FileText className="w-6 h-6" />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Downloaded PDFs</p>
                <p className="text-2xl font-bold text-foreground">{data?.stats.downloaded_pdfs ?? '—'}</p>
              </div>
            </div>
            <div className="p-4 rounded-xl border border-border bg-card flex items-center gap-4">
              <div className="p-3 rounded-lg bg-primary/10 text-primary">
                <Layers className="w-6 h-6" />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Preprocessed Acts</p>
                <p className="text-2xl font-bold text-foreground">{data?.stats.processed_documents ?? '—'}</p>
              </div>
            </div>
            <div className="p-4 rounded-xl border border-border bg-card flex items-center gap-4">
              <div className="p-3 rounded-lg bg-primary/10 text-primary">
                <Database className="w-6 h-6" />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Indexed ChromaDB Chunks</p>
                <p className="text-2xl font-bold text-foreground">{data?.stats.indexed_chunks ?? '—'}</p>
              </div>
            </div>
          </div>

          {/* Pipeline Stages */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {/* Stage 1: Download or Upload */}
            <div className="p-5 rounded-xl border border-border bg-card space-y-4 flex flex-col justify-between">
              <div className="space-y-3">
                <div className="flex items-center gap-2 text-primary font-semibold">
                  <Download className="w-4 h-4" />
                  <span>1. Fetch / Upload PDFs</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  Run <code>download_acts.py</code> against India Code DSpace API or upload a custom legal PDF.
                </p>
                <div className="space-y-2">
                  <label className="text-xs text-muted-foreground">Source Collection</label>
                  <select
                    value={scopeIdx}
                    onChange={(e) => setScopeIdx(Number(e.target.value))}
                    disabled={isRunning}
                    className="w-full h-9 rounded-md border border-input bg-background px-3 text-xs text-foreground"
                  >
                    {SCOPES.map((s, i) => (
                      <option key={s.label} value={i}>{s.label}</option>
                    ))}
                  </select>
                  <label className="text-xs text-muted-foreground block">Limit (0 = all)</label>
                  <Input
                    type="number"
                    min={0}
                    value={limit}
                    onChange={(e) => setLimit(Number(e.target.value))}
                    disabled={isRunning}
                    className="h-9 text-xs"
                  />
                </div>
              </div>
              <div className="space-y-2 pt-2">
                <Button
                  className="w-full gap-2"
                  disabled={isRunning}
                  onClick={() =>
                    triggerStage('download', {
                      limit,
                      scope: selectedScope.value,
                      query: selectedScope.query,
                    })
                  }
                >
                  <Play className="w-4 h-4" /> Run Download
                </Button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf"
                  className="hidden"
                  onChange={handleUploadPdf}
                />
                <Button
                  variant="outline"
                  className="w-full gap-2"
                  disabled={isRunning || uploading}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload className="w-4 h-4" /> {uploading ? 'Uploading...' : 'Upload & Auto-Index PDF'}
                </Button>
              </div>
            </div>

            {/* Stage 2: Preprocess */}
            <div className="p-5 rounded-xl border border-border bg-card space-y-4 flex flex-col justify-between">
              <div className="space-y-3">
                <div className="flex items-center gap-2 text-primary font-semibold">
                  <Layers className="w-4 h-4" />
                  <span>2. Preprocess &amp; OCR</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  Runs <code>pdf_processor.py</code>: language detection (EN/HI), PyMuPDF text extraction, Tesseract OCR fallback, and 12-stage text cleaning with checkpointing.
                </p>
              </div>
              <Button
                className="w-full gap-2"
                disabled={isRunning}
                onClick={() => triggerStage('preprocess')}
              >
                <Play className="w-4 h-4" /> Run Preprocessing
              </Button>
            </div>

            {/* Stage 3: Chunk & Index */}
            <div className="p-5 rounded-xl border border-border bg-card space-y-4 flex flex-col justify-between">
              <div className="space-y-3">
                <div className="flex items-center gap-2 text-primary font-semibold">
                  <Database className="w-4 h-4" />
                  <span>3. Chunk, Embed &amp; Reload</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  Runs <code>vector_store_creator.py</code>: splits into 2000/500 chunks, embeds via <code>all-MiniLM-L6-v2</code>, stores in ChromaDB, and hot-reloads BM25 + RAG.
                </p>
              </div>
              <Button
                className="w-full gap-2"
                disabled={isRunning}
                onClick={() => triggerStage('index')}
              >
                <Play className="w-4 h-4" /> Run Indexing
              </Button>
            </div>
          </div>

          {/* Live Progress & Logs */}
          <div className="p-5 rounded-xl border border-border bg-card space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {data?.status === 'running' && <Loader2 className="w-4 h-4 animate-spin text-primary" />}
                {data?.status === 'completed' && <CheckCircle2 className="w-4 h-4 text-green-500" />}
                {data?.status === 'failed' && <AlertCircle className="w-4 h-4 text-red-500" />}
                <span className="font-semibold text-sm text-foreground">
                  Status: <span className="uppercase">{data?.status || 'idle'}</span>
                  {data?.stage && data.stage !== 'none' ? ` (${data.stage})` : ''}
                </span>
              </div>
              <span className="text-xs text-muted-foreground">{data?.message || 'Ready'}</span>
            </div>

            <div className="w-full h-2.5 bg-muted rounded-full overflow-hidden">
              <div
                className="h-full bg-primary transition-all duration-300"
                style={{ width: `${data?.progress ?? 0}%` }}
              />
            </div>

            <div className="bg-black/60 border border-border rounded-lg p-3 h-64 overflow-y-auto font-mono text-xs text-green-400 space-y-1">
              {data?.logs && data.logs.length > 0 ? (
                data.logs.map((line, i) => (
                  <div key={i} className="whitespace-pre-wrap break-all">{line}</div>
                ))
              ) : (
                <div className="text-muted-foreground">No pipeline logs yet. Start any stage above to stream live output.</div>
              )}
              <div ref={logEndRef} />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Pipeline;
