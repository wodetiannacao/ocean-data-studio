"""Bounded table import with explicit, inspectable parsing options.
The data source remains untouched; preview is a prefix, import validates every row.
"""
from __future__ import annotations
import codecs,csv,re,math,itertools,warnings
from pathlib import Path
from datetime import datetime,date,time,timedelta
from collections import Counter
from contextlib import contextmanager
import numpy as np,pandas as pd
from .data import Problem,MAX_CELLS,_xlsx_guard
from .timeaxis import convert

EXTS={'.txt','.csv','.tsv','.xls','.xlsx'}
ENCODINGS={'utf-8','utf-8-sig','gb18030','utf-16','utf-16-le','utf-16-be','cp1252'}
DELIMITERS={'comma':',','tab':'\t','semicolon':';','pipe':'|','space':None}
NA={'','NA','N/A','NaN','nan','NULL','null','None','<NA>','#N/A','#NA','n/a','-NaN','-nan','1.#IND','-1.#IND','1.#QNAN','-1.#QNAN'}
TIME_FORMATS={'auto','iso','custom','matlab','unix_s','unix_ms','excel1900','excel1904'}
MAX_HEADER=10000
MAX_PREVIEW_COLS=30

def is_table(path):return Path(path).suffix.lower() in EXTS

def setting_number(v,default,lo=0,hi=MAX_HEADER):
    if v is None or v=='':return default
    try:n=int(v)
    except (ValueError,TypeError):raise Problem('行号必须为整数')
    if isinstance(v,float) and v!=n or not lo<=n<=hi:raise Problem('行号超出可配置范围（1–10000，0 表示无表头）')
    return n

def encoding_for(path,key):
    if key not in ('auto',None,'') and key not in ENCODINGS:raise Problem('不支持该编码')
    if key not in ('auto',None,''):return key
    with open(path,'rb') as f:a=f.read(131072)
    if a.startswith(codecs.BOM_UTF8):return 'utf-8-sig'
    if a.startswith((codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE)):return 'utf-16'
    if len(a)>4 and a[1::2].count(0)>len(a)//5:return 'utf-16-le'
    if len(a)>4 and a[::2].count(0)>len(a)//5:return 'utf-16-be'
    for enc in ('utf-8','gb18030'):
        try:codecs.getincrementaldecoder(enc)('strict').decode(a,final=False);return enc
        except UnicodeDecodeError:pass
    raise Problem('编码无法自动判断，请手工选择 UTF-8、GB18030 或 UTF-16')

def clean_row(row):
    row=list(row)
    while row and (row[-1] is None or row[-1]==''):row.pop()
    return row

def isblank(row):return not row or all(v is None or str(v).strip()=='' for v in row)
def bounded_lines(fp):
    # Bound one pathological physical line before Python allocates the entire
    # line. This is a parsing guard, not a file-upload size limit.
    cap=4*1024**2
    while True:
        line=fp.readline(cap+1)
        if not line:break
        if len(line)>cap:raise Problem('文本单行超过安全解析范围；请按行整理数据')
        yield line

def text_records(fp,k):
    fp=bounded_lines(fp)
    if k=='space':
        for i,line in enumerate(fp,1):
            row=[v[1:-1].replace('""','"') if v.startswith('"') and v.endswith('"') else v for v in re.findall(r'"(?:[^"]|"")*"|\S+',line.strip())]
            yield i,row
    else:
        reader=csv.reader(fp,delimiter=DELIMITERS[k],skipinitialspace=True,strict=True)
        last=0
        for row in reader:
            yield last+1,row;last=reader.line_num

@contextmanager
def rows_for(path,settings,preview=False):
    """Yield sheets, actual sheet, and physical row records."""
    ext=Path(path).suffix.lower()
    if ext=='.xlsx':
        import openpyxl
        _xlsx_guard(path)
        book=openpyxl.load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            sheets=book.sheetnames;sheet=settings.get('sheet') or sheets[0]
            if sheet not in sheets:raise Problem('工作表不存在')
            ws=book[sheet]
            if ws.max_column and ws.max_column>MAX_CELLS:raise Problem('工作表列数超限')
            # Read-only Excel, no forward fill of merged cells or formula evaluation.
            maxcol=min(ws.max_column or 256,256) if preview else ws.max_column
            rows=((i,clean_row(r)) for i,r in enumerate(ws.iter_rows(values_only=True,max_col=maxcol),1))
            yield sheets,sheet,rows
        finally:book.close()
    elif ext=='.xls':
        import xlrd
        book=xlrd.open_workbook(path,on_demand=True)
        try:
            sheets=book.sheet_names();sheet=settings.get('sheet') or sheets[0]
            if sheet not in sheets:raise Problem('工作表不存在')
            ws=book.sheet_by_name(sheet)
            def val(c):
                if c.ctype==xlrd.XL_CELL_DATE:return xlrd.xldate_as_datetime(c.value,book.datemode)
                if c.ctype in (xlrd.XL_CELL_EMPTY,xlrd.XL_CELL_BLANK,xlrd.XL_CELL_ERROR):return None
                return c.value
            rows=((i+1,clean_row([val(c) for c in ws.row(i)[:256 if preview else ws.ncols]])) for i in range(ws.nrows))
            yield sheets,sheet,rows
        finally:book.release_resources()
    else:
        try:
            with open(path,'r',encoding=settings['encoding'],newline='') as fp:
                yield [],'',text_records(fp,settings['delimiter'])
        except UnicodeDecodeError:raise Problem('文件内容与所选编码不一致，请修改编码')
        except csv.Error as e:raise Problem('文本分隔或引号错误：'+str(e))

def data_like(v):
    if v is None or str(v).strip() in NA:return False
    if isinstance(v,(datetime,date,time,int,float,np.number)):return True
    s=str(v).strip()
    try:float(s);return True
    except ValueError:return bool(re.match(r'^\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:$|\s|T)',s))

def best_block(rows):
    usable=[(i,r) for i,r in rows if not isblank(r)]
    if not usable:return (0,1,0,0)
    best=None
    for j,(i,r) in enumerate(usable):
        n=len(r);k=j
        while k<len(usable) and len(usable[k][1])==n:k+=1
        run=k-j
        # Prefer consistent numerical tables; avoid counting title/notes
        # as data. One-column files remain supported.
        numeric=sum(any(data_like(v) for v in x) for _,x in usable[j:k])
        score=(run*min(n,12)+2*numeric,numeric,n,-j)
        if best is None or score>best[0]:best=(score,j,n,run)
    _,j,n,run=best;i,r=usable[j]
    data_count=sum(data_like(v) for v in r)
    # Header labels may include text columns; dates/numeric first row signal data.
    has_header=data_count==0 or (data_count<len(r)/2 and j+1<len(usable) and sum(data_like(v) for v in usable[j+1][1])>data_count)
    return (i if has_header else 0,(usable[j+1][0] if has_header and j+1<len(usable) else i+1) if has_header else i,n,run)

def detect(path,opts):
    ext=Path(path).suffix.lower()
    if not isinstance(opts,(dict,type(None))):raise Problem('导入参数无效')
    cfg=dict(opts or {})
    cfg['sheet']=str(cfg.get('sheet') or '')[:128]
    notes=[]
    if ext not in ('.xls','.xlsx'):
        enc=encoding_for(path,cfg.get('encoding','auto'));cfg['encoding']=enc
        delim=cfg.get('delimiter','auto')
        if delim=='auto':
            choices=[]
            for d in DELIMITERS:
                try:
                    with rows_for(path,{**cfg,'delimiter':d},True) as (_,_,it):
                        rr=list(itertools.islice(it,48))
                    h,start,w,run=best_block(rr)
                    # Favor explicit delimiters over whitespace when equally plausible.
                    score=(run*min(w,12),w,run,d!='space')
                    choices.append((score,d,rr))
                except Problem:continue
            if not choices:raise Problem('无法检测分隔符，请手工选择')
            _,delim,rr=max(choices,key=lambda q:q[0])
        if delim not in DELIMITERS:raise Problem('不支持该分隔符')
        cfg['delimiter']=delim
    else:cfg['encoding']='';cfg['delimiter']=''
    with rows_for(path,cfg,True) as (sheets,sheet,it):
        rr=list(itertools.islice(it,48))
    cfg['sheet']=sheet
    h,start,w,run=best_block(rr)
    if not rr or w<1:raise Problem('表格为空或无法识别；请检查编码及工作表')
    cfg['header_line']=setting_number(cfg.get('header_line'),h)
    default_start=cfg['header_line']+1 if 'header_line' in (opts or {}) and cfg['header_line'] else start
    cfg['data_start']=setting_number(cfg.get('data_start'),default_start,1)
    if cfg['header_line'] and cfg['data_start']<=cfg['header_line']:raise Problem('数据起始行必须在表头之后')
    cfg['time_mode']=cfg.get('time_mode','none')
    if cfg['time_mode'] not in ('none','column','components'):raise Problem('时间列配置无效')
    cfg['time_column']=str(cfg.get('time_column',''))[:200]
    cfg['time_format']=cfg.get('time_format','auto')
    if cfg['time_format'] not in TIME_FORMATS:raise Problem('不支持该导入时间格式')
    cfg['time_pattern']=str(cfg.get('time_pattern',''))[:120]
    parts=cfg.get('time_parts',{})
    if not isinstance(parts,dict):raise Problem('年月日配置无效')
    cfg['time_parts']={k:str(parts.get(k,'') or '')[:200] for k in ('year','month','day','hour','minute','second')}
    allowed=set(('sheet','encoding','delimiter','header_line','data_start','time_mode','time_column','time_format','time_pattern','time_parts'))
    cfg={k:v for k,v in cfg.items() if k in allowed}
    if ext in ('.xlsx','.xls'):
        notes.append('合并单元格保留空白；多层表头请选择一行或无表头，不自动补齐、拼接或计算公式。')
    if cfg['header_line']>1 or cfg['data_start']>2:notes.append('跳过说明/单位行只影响当前导入视图；文件原文不变。')
    if run<2:notes.append('自动识别依据较少，请检查表头和分隔符。')
    return cfg,sheets,notes

def colname(v,i):
    return str(v).strip() if v is not None and str(v).strip() else '列'+str(i+1)

def names_for(h,n):
    if n<=0:raise Problem('没有可读取的表格列')
    if n>MAX_CELLS:raise Problem('表格列数超过安全限制')
    names=[];used=set()
    for i in range(n):
        base=colname(h[i] if h and i<len(h) else None,i);name=base;idx=2
        while name in used:name=base+'_'+str(idx);idx+=1
        used.add(name);names.append(name)
    return names

def tidy(row,n,i):
    # Text may end in empty fields; retain missing values rather than
    # changing column mapping. Excel trailing formatting-only blanks removed.
    if len(row)>n and any(v is not None and str(v).strip()!='' for v in row[n:]):
        raise Problem(f'第 {i} 行列数超过表头/首条数据，请校正分隔符或表头')
    return list(row[:n])+[None]*max(0,n-len(row))

def parse_rows(path,cfg,preview):
    hdr=None;names=None;data=[];raw=[];rownums=[];n=0
    with rows_for(path,cfg,preview) as (_,_,it):
        for i,r in it:
            if preview and (len(raw)<7 or cfg['header_line']-1<=i<=cfg['data_start']+13):
                raw.append({'row':i,'cells':[show(v) for v in r[:MAX_PREVIEW_COLS]]})
            if cfg['header_line'] and i==cfg['header_line']:
                if isblank(r):raise Problem('指定表头行为空')
                hdr=r;names=names_for(hdr,len(hdr))
            if i<cfg['data_start'] or isblank(r):continue
            if cfg['header_line'] and hdr is None:raise Problem('未找到指定表头行')
            if names is None:names=names_for(None,len(r))
            if not preview and (len(data)+1)*len(names)>MAX_CELLS:raise Problem('表格超过 100 万单元格（解析安全限制）；请按变量或时间拆分，不会静默截断')
            data.append(tidy(r,len(names),i));rownums.append(i)
            if preview and len(data)>=12:break
            if preview and i>MAX_HEADER+30:break
    if names is None or not data:raise Problem('指定范围没有数据行，请修改表头或起始行')
    df=pd.DataFrame(data,columns=names)
    for j,k in enumerate(names):
        c=df[k].map(lambda v: None if isinstance(v,str) and v in NA else v)
        # Prevent binary64 rounding of large integer identifiers when a numeric
        # column also contains missing values. Read exact pre-inference cells.
        integer_cells=[];integers=True
        for row in data:
            v=row[j]
            if v is None or isinstance(v,str) and v in NA:integer_cells.append(None)
            elif isinstance(v,(int,np.integer)) and not isinstance(v,(bool,np.bool_)):integer_cells.append(int(v))
            elif isinstance(v,str) and re.fullmatch(r'[+-]?\d{1,90}',v.strip()):integer_cells.append(int(v))
            else:integers=False;break
        if integers:
            actual=[v for v in integer_cells if v is not None]
            if actual and max(abs(min(actual)),abs(max(actual)))>2**53:
                lo,hi=min(actual),max(actual)
                if -(2**63)<=lo and hi<2**63:df[k]=pd.array(integer_cells,dtype='Int64')
                elif 0<=lo and hi<2**64:df[k]=pd.array(integer_cells,dtype='UInt64')
                else:df[k]=pd.Series([str(v) if v is not None else None for v in integer_cells],dtype=object)
                continue
        # Numeric columns remain numerical; mixed text never guessed as time.
        nn=pd.to_numeric(c,errors='coerce') if not pd.api.types.is_datetime64_any_dtype(c) and not any(isinstance(v,(datetime,date,time)) for v in c.head(12)) else None
        if nn is not None and (nn.notna()|c.isna()).all():df[k]=nn
        else:df[k]=c
    return df,rownums,raw

def show(v):
    if v is None or v is pd.NaT:return None
    if isinstance(v,(datetime,date,time)):return v.isoformat()
    if isinstance(v,(float,np.floating)):
        return float(v) if np.isfinite(v) else None
    if isinstance(v,(int,np.integer)):return int(v)
    try:
        if pd.isna(v):return None
    except (ValueError,TypeError):pass
    return str(v)[:260]

def time_name(df):
    n='导入时间';i=2
    while n in df.columns:n=f'导入时间_{i}';i+=1
    return n

def derived_time(df,cfg):
    """Only explicit requests create a new derived coordinate; no original column changes."""
    mode=cfg['time_mode']
    if mode=='none':return None
    if mode=='column':
        name=cfg['time_column']
        if name not in df:raise Problem('请选择存在的时间列')
        fmt=cfg['time_format'];a=df[name].to_numpy()
        if fmt=='custom':
            if not cfg['time_pattern']:raise Problem('请输入明确日期格式，例如 %Y/%m/%d %H:%M')
            result=[]
            for v in a:
                try:result.append(datetime.strptime(str(v),cfg['time_pattern']).isoformat())
                except (ValueError,TypeError):result.append(None)
            return np.asarray(result,dtype=object)
        return np.asarray(convert(a,{'format':fmt})['labels'],dtype=object)
    parts=cfg['time_parts']
    if any(parts.get(k) not in df.columns for k in ('year','month','day')):raise Problem('请选择年、月、日三列')
    for k,v in parts.items():
        if v and v not in df.columns:raise Problem('时间组合列不存在')
    chosen=[v for v in parts.values() if v]
    if len(chosen)!=len(set(chosen)):raise Problem('年月日时分秒需使用不同列')
    result=[]
    arrays={k:df[v].to_numpy() if v else np.zeros(len(df),dtype=int) for k,v in parts.items()}
    for i in range(len(df)):
        try:
            vals=[float(arrays[k][i]) for k in ('year','month','day','hour','minute','second')]
            if any(not math.isfinite(v) or v!=int(v) for v in vals[:5]) or not 0<=vals[5]<60:raise ValueError()
            a=datetime(*[int(v) for v in vals[:5]],int(vals[5]),round((vals[5]%1)*1000000))
            result.append(a.isoformat())
        except (ValueError,TypeError,OverflowError):result.append(None)
    return np.asarray(result,dtype=object)

def preview_table(path,opts=None):
    cfg,sheets,notes=detect(path,opts or {})
    result={'kind':'excel' if sheets else 'text','settings':cfg,'sheets':sheets,'warnings':notes,'headers':[],'rows':[],'raw':[],'error':'','time_preview':None}
    try:
        with rows_for(path,cfg,True) as (_,_,it):
            result['raw']=[{'row':i,'cells':[show(v) for v in r[:MAX_PREVIEW_COLS]]} for i,r in itertools.islice(it,16)]
        df,rownums,raw=parse_rows(path,cfg,True)
        if len(df.columns)>MAX_PREVIEW_COLS:result['warnings'].append('仅显示前30列；应用时读取完整列，不截断。')
        result.update(headers=df.columns.tolist(),rows=[[show(v) for v in r[:MAX_PREVIEW_COLS]] for r in df.itertuples(index=False,name=None)],raw=raw,rownums=rownums,preview_columns=min(len(df.columns),MAX_PREVIEW_COLS))
        if cfg['time_mode']!='none':
            a=derived_time(df,cfg);result['time_preview']={'name':time_name(df),'values':list(a),'invalid':sum(v is None for v in a)}
    except Problem as e:result['error']=str(e)
    return result

def read_table(path,opts=None):
    cfg,sheets,_=detect(path,opts or {})
    df,_,_=parse_rows(path,cfg,False)
    if cfg['time_mode']!='none':
        # Validate selected columns and explicit parser on a prefix. The
        # derived variable is evaluated on requested slices, not on all rows.
        derived_time(df.iloc[:min(12,len(df))],cfg)
    return df,cfg,sheets
