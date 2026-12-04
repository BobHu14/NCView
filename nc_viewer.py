"""Lazy NetCDF metadata and slice reader. No GUI dependency._AUTH:HYW"""

from __future__ import annotations
import sys, os, traceback
from pathlib import Path
import numpy as np
os.environ["QT_API"] = "pyqt5"
from PyQt5.QtCore import Qt, QObject, pyqtSignal, pyqtSlot, QRunnable, QThreadPool, QTimer
from PyQt5.QtWidgets import (QAction,QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QSplitter,QTreeWidget,QTreeWidgetItem,QPlainTextEdit,QTabWidget,QLabel,QPushButton,QLineEdit,QComboBox,QSpinBox,QFileDialog,QMessageBox,QScrollArea,QCheckBox,QToolButton)
from matplotlib.figure import Figure
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg, NavigationToolbar2QT
from nc_core import metadata, axes_for, spatial_dims, load_slice


class Signals(QObject):
    done=pyqtSignal(str,int,object)
    error=pyqtSignal(str,int,str)

class Job(QRunnable):
    def __init__(self, kind, token, fn, *args):
        super().__init__(); self.kind=kind; self.token=token; self.fn=fn; self.args=args; self.signals=Signals()
    def run(self):
        try: self.signals.done.emit(self.kind,self.token,self.fn(*self.args))
        except Exception: self.signals.error.emit(self.kind,self.token,traceback.format_exc())


def attrs_text(attrs):
    return '\n'.join(f'{k}: {v}' for k,v in attrs.items()) or '无属性'


def size_text(n):
    for unit in ('B','KB','MB','GB','TB'):
        if n<1024 or unit=='TB': return f'{n:.2f} {unit}'
        n/=1024


class Viewer(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle('NC Viewer | NetCDF 快速浏览器'); self.resize(1400,850); self.setAcceptDrops(True)
        self.meta=None; self.name=None; self.candidates={}; self.controls={}; self.result=None; self.file_id=0; self.plot_id=0; self.jobs={}; self.busy_plot=False; self.pending=False; self.building=False
        self.pool=QThreadPool(self); self.pool.setMaxThreadCount(1)
        self.timer=QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(120); self.timer.timeout.connect(self.request_plot)
        self.setup()

    def setup(self):
        bar=self.addToolBar('文件'); bar.setMovable(False)
        for label,fn,shortcut in [('打开 NC 文件',self.open_dialog,'Ctrl+O'),('导出图片',self.save,'Ctrl+S'),('刷新绘图',self.request_plot,'F5')]:
            a=QAction(label,self); a.triggered.connect(fn); a.setShortcut(shortcut); bar.addAction(a)
        self.path_label=QLabel('  请打开或拖入 NetCDF 文件'); self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse); bar.addWidget(self.path_label)
        splitter=QSplitter(); self.setCentralWidget(splitter)
        left=QWidget(); ll=QVBoxLayout(left); ll.setContentsMargins(10,10,10,10)
        ll.addWidget(QLabel('变量列表 / Variables')); self.filter=QLineEdit(); self.filter.setPlaceholderText('筛选变量名、维度、单位…'); self.filter.textChanged.connect(self.apply_filter); ll.addWidget(self.filter)
        self.tree=QTreeWidget(); self.tree.setColumnCount(4); self.tree.setHeaderLabels(['变量','维度','形状','单位']); self.tree.setRootIsDecorated(False); self.tree.setAlternatingRowColors(True); self.tree.setColumnWidth(0,115); self.tree.setColumnWidth(1,130); self.tree.setColumnWidth(2,95); self.tree.currentItemChanged.connect(self.select_var); ll.addWidget(self.tree,3)
        self.tabs=QTabWidget(); self.file_info=QPlainTextEdit(); self.var_info=QPlainTextEdit(); self.dim_info=QPlainTextEdit()
        for title,w in [('变量属性',self.var_info),('文件属性',self.file_info),('维度',self.dim_info)]: w.setReadOnly(True); self.tabs.addTab(w,title)
        ll.addWidget(self.tabs,2); splitter.addWidget(left)
        right=QWidget(); rl=QVBoxLayout(right); rl.setContentsMargins(10,10,10,10)
        self.plot_title=QLabel('选择左侧变量以绘制'); self.plot_title.setStyleSheet('font-weight:600;font-size:16px;'); rl.addWidget(self.plot_title)
        top=QHBoxLayout(); self.xbox=QComboBox(); self.ybox=QComboBox(); self.cmap=QComboBox(); self.cmap.addItems(['viridis','turbo','jet','RdBu_r','coolwarm','plasma','inferno','cividis','Blues','gray']); self.res=QComboBox(); self.res.addItem('快速 400',400); self.res.addItem('标准 800',800); self.res.addItem('精细 1600',1600); self.res.setCurrentIndex(1)
        for label,w in [('X',self.xbox),('Y',self.ybox),('色标',self.cmap),('分辨率',self.res)]: top.addWidget(QLabel(label)); top.addWidget(w,1)
        rl.addLayout(top)
        self.xbox.currentIndexChanged.connect(self.axes_changed); self.ybox.currentIndexChanged.connect(self.axes_changed); self.res.currentIndexChanged.connect(self.queue_plot); self.cmap.currentIndexChanged.connect(self.redraw)
        row=QHBoxLayout(); self.auto=QCheckBox('自动更新'); self.auto.setChecked(True); self.auto.toggled.connect(self.queue_plot); row.addWidget(self.auto)
        row.addWidget(QLabel('色标范围')); self.vmin=QLineEdit(); self.vmax=QLineEdit(); self.vmin.setPlaceholderText('自动最小'); self.vmax.setPlaceholderText('自动最大'); self.vmin.setMaximumWidth(95); self.vmax.setMaximumWidth(95); row.addWidget(self.vmin); row.addWidget(self.vmax); self.vmin.editingFinished.connect(self.redraw); self.vmax.editingFinished.connect(self.redraw)
        row.addStretch(); b=QPushButton('绘制 / 更新'); b.clicked.connect(self.request_plot); row.addWidget(b); rl.addLayout(row)
        self.dim_scroll=QScrollArea(); self.dim_scroll.setWidgetResizable(True); self.dim_scroll.setMaximumHeight(185); self.dim_scroll.hide(); rl.addWidget(self.dim_scroll)
        self.fig=Figure(figsize=(8,6),layout='constrained'); self.canvas=FigureCanvasQTAgg(self.fig); self.nav=NavigationToolbar2QT(self.canvas,self); rl.addWidget(self.nav); rl.addWidget(self.canvas,1)
        self.detail=QLabel('支持规则网格、曲线网格及非结构网格点位预览'); self.detail.setWordWrap(True); rl.addWidget(self.detail)
        splitter.addWidget(right); splitter.setSizes([470,930]); splitter.setStretchFactor(1,1); self.statusBar().showMessage('就绪')
        self.setStyleSheet('QTreeWidget, QPlainTextEdit { font-size:12px; } QLineEdit, QComboBox, QSpinBox { padding:4px; } QPushButton {padding:6px 12px;}')

    def open_dialog(self):
        p,_=QFileDialog.getOpenFileName(self,'选择 NetCDF 文件','','NetCDF (*.nc *.nc4 *.cdf *.netcdf);;所有文件 (*)');
        if p: self.open_file(p)
    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()): e.acceptProposedAction()
    def dropEvent(self,e):
        for u in e.mimeData().urls():
            if u.isLocalFile() and os.path.isfile(u.toLocalFile()): self.open_file(u.toLocalFile()); break
        e.acceptProposedAction()
    def submit(self,kind,token,fn,*args):
        job=Job(kind,token,fn,*args); self.jobs[(kind,token)]=job; job.signals.done.connect(self.job_done); job.signals.error.connect(self.job_error); self.pool.start(job)
    def open_file(self,p):
        self.file_id+=1; self.plot_id+=1; self.timer.stop(); self.pending=False; self.meta=None; self.name=None; self.result=None; self.controls={}; self.tree.clear(); self.file_info.clear(); self.var_info.clear(); self.dim_info.clear(); self.dim_scroll.hide(); self.fig.clear(); self.canvas.draw_idle(); self.path_label.setText('  '+p); self.statusBar().showMessage('正在读取文件元数据…'); self.plot_title.setText('正在打开文件…'); self.detail.setText('正在读取元数据…'); self.submit('file',self.file_id,metadata,p)
    @pyqtSlot(str, int, object)
    def job_done(self,kind,token,result):
        self.jobs.pop((kind,token),None)
        if kind=='file':
            if token!=self.file_id: return
            self.meta=result; self.populate(); self.statusBar().showMessage('文件读取完成'); return
        self.busy_plot=False
        if token==self.plot_id and self.meta:
            self.result=result; self.redraw(); self.statusBar().showMessage('切片读取完成')
        if self.pending: self.pending=False; self.request_plot()
    @pyqtSlot(str, int, str)
    def job_error(self,kind,token,err):
        self.jobs.pop((kind,token),None)
        if kind=='plot': self.busy_plot=False
        current=(token==self.file_id if kind=='file' else token==self.plot_id)
        if current:
            self.statusBar().showMessage('读取失败'); self.detail.setText(err.splitlines()[-1]); self.plot_title.setText('读取失败' if kind=='file' else '绘图数据读取失败')
            if kind=='file':
                msg=QMessageBox(self); msg.setIcon(QMessageBox.Warning); msg.setText('无法打开文件'); msg.setDetailedText(err); msg.exec_()
        if kind=='plot' and self.pending: self.pending=False; self.request_plot()
    def populate(self):
        m=self.meta; self.file_info.setPlainText(f"文件: {m['path']}\n大小: {size_text(m['size'])}\n格式: {m['format']}\n变量数: {len(m['variables'])}\n\n全局属性\n{attrs_text(m['attrs'])}")
        self.dim_info.setPlainText('\n'.join(f'{k}: {v}' for k,v in m['dims'].items())); self.tree.clear(); first=None
        for name,v in sorted(m['variables'].items(),key=lambda p:(p[1]['coord'],p[0].lower())):
            item=QTreeWidgetItem([name,', '.join(v['dims']),' × '.join(map(str,v['shape'])) or '标量',v['units']]); item.setToolTip(0,v['long_name'] or name); self.tree.addTopLevelItem(item)
            if first is None and v['numeric'] and len(v['dims'])>=2: first=item
        self.apply_filter(); self.plot_title.setText('选择变量');
        if first is not None: self.tree.setCurrentItem(first)
    def apply_filter(self):
        s=self.filter.text().casefold()
        for i in range(self.tree.topLevelItemCount()):
            it=self.tree.topLevelItem(i); it.setHidden(s not in ' '.join(it.text(j) for j in range(4)).casefold())
    def select_var(self,item,old):
        if not item or not self.meta: return
        self.plot_id+=1; self.pending=False; self.timer.stop(); self.result=None; self.fig.clear(); self.canvas.draw_idle(); self.name=item.text(0); v=self.meta['variables'][self.name]; self.plot_title.setText(self.name+'  '+v['long_name']); self.tabs.setCurrentWidget(self.var_info)
        self.var_info.setPlainText(f"变量: {self.name}\n维度: {', '.join(v['dims'])}\n形状: {v['shape']}\n存储类型: {v['dtype']}\n解码类型: {v['decoded_dtype']}\n\n变量属性\n{attrs_text(v['attrs'])}")
        self.building=True; self.candidates,x,y=axes_for(self.meta,self.name)
        for box,key in [(self.xbox,x),(self.ybox,y)]:
            box.clear(); box.addItem('无 / 一维',None)
            for k,c in self.candidates.items(): box.addItem(c['label'],k)
            box.setCurrentIndex(max(0,box.findData(key)))
        self.building=False; self.rebuild_dims(); self.request_plot()
    def axes_changed(self,*_):
        if self.building or not self.name: return
        self.rebuild_dims(); self.queue_plot()
    def get_spatial(self):
        dims=self.meta['variables'][self.name]['dims']; x=self.xbox.currentData(); y=self.ybox.currentData()
        if x and y: return spatial_dims(self.candidates,x,y,dims)
        if x or y: raise ValueError('二维图需要同时选择 X、Y；一维图请将二者均设为无。')
        return dims[-1:] if dims else ()
    def rebuild_dims(self):
        old={d:s.value() for d,(s,l) in self.controls.items()}; self.controls={}; w=QWidget(); form=QFormLayout(w)
        try: sd=self.get_spatial()
        except ValueError as e: self.detail.setText(str(e)); self.dim_scroll.hide(); return
        for d in self.meta['variables'][self.name]['dims']:
            if d in sd: continue
            n=self.meta['dims'][d]; spin=QSpinBox(); spin.setRange(0,max(0,n-1)); spin.setValue(min(old.get(d,0),max(0,n-1))); spin.setKeyboardTracking(False); lab=QLabel('坐标值待读取'); line=QHBoxLayout(); line.addWidget(spin); line.addWidget(lab,1)
            spin.valueChanged.connect(self.queue_plot); spin.valueChanged.connect(lambda _,l=lab:l.setText('坐标值待读取')); self.controls[d]=(spin,lab); form.addRow(f'{d}  (0–{max(0,n-1)})',line)
        self.dim_scroll.setWidget(w); self.dim_scroll.setVisible(bool(self.controls))
    def queue_plot(self,*_):
        self.plot_id+=1; self.result=None; self.pending=False
        if self.auto.isChecked() and self.name: self.timer.start()
        elif self.name: self.detail.setText('选择已变化，点击绘制 / 更新。')
    def request_plot(self,*_):
        self.timer.stop()
        if not self.meta or not self.name: return
        if not self.meta['variables'][self.name]['numeric']: self.detail.setText('非数值变量：仅显示元数据。'); return
        try: self.get_spatial()
        except ValueError as e: self.detail.setText(str(e)); return
        self.plot_id+=1
        if self.busy_plot: self.pending=True; return
        self.busy_plot=True; self.statusBar().showMessage('正在读取当前切片…'); indices={d:s.value() for d,(s,l) in self.controls.items()}; res=self.res.currentData(); self.submit('plot',self.plot_id,load_slice,self.meta['path'],self.name,self.xbox.currentData(),self.ybox.currentData(),indices,res,min(500000,res*res))
    def redraw(self,*_):
        #HYW_ATTO
        r=self.result
        if not r: return
        try:
            vmin=float(self.vmin.text()) if self.vmin.text().strip() else None; vmax=float(self.vmax.text()) if self.vmax.text().strip() else None
            if vmin is not None and not np.isfinite(vmin) or vmax is not None and not np.isfinite(vmax) or vmin is not None and vmax is not None and vmin>=vmax: raise ValueError('色标上下限必须为有限数值，且最小值小于最大值。')
        except ValueError as e: self.detail.setText('色标范围无效：'+str(e)); return
        self.fig.clear(); ax=self.fig.add_subplot(111); data=r['data']; x=r['x']; y=r['y']; kind=r['kind']; cmap=self.cmap.currentText(); kw=dict(cmap=cmap,vmin=vmin,vmax=vmax); artist=None
        try:
            if kind=='grid' and np.all(np.isfinite(x)) and np.all(np.isfinite(y)):
                artist=ax.pcolormesh(x,y,data,shading='auto',**kw)
            elif kind=='mesh' and np.all(np.isfinite(x)) and np.all(np.isfinite(y)):
                artist=ax.pcolormesh(x,y,data,shading='auto',**kw)
            elif kind in ('grid','mesh','points'):
                if kind=='grid': x,y=np.meshgrid(x,y)
                ok=np.isfinite(x)&np.isfinite(y)&np.isfinite(data); artist=ax.scatter(x[ok],y[ok],c=data[ok],s=5,linewidths=0,**kw)
            elif kind=='line': ax.plot(x,data,lw=1.2); ax.set_ylabel(r['units']); ax.grid(alpha=.2)
            else: ax.text(.5,.5,str(data.item())+' '+r['units'],ha='center',va='center',transform=ax.transAxes,fontsize=20); ax.set_axis_off()
            if artist is not None: self.fig.colorbar(artist,ax=ax,label=r['units']); ax.set_ylabel(r['ylabel'])
            if kind!='scalar': ax.set_xlabel(r['xlabel'])
            for d,l in r['labels'].items():
                if d in self.controls: self.controls[d][1].setText(l)
            ax.set_title(r['name']+' | '+', '.join(f'{d}={l}' for d,l in r['labels'].items()) if r['labels'] else r['name'],fontsize=10)
            self.canvas.draw_idle(); finite=data[np.isfinite(data)]; stat=f'最小 {finite.min():.7g}  最大 {finite.max():.7g}  平均 {finite.mean():.7g}' if finite.size else '无有效数据'; self.detail.setText(f"原始形状 {r['shape']} | 当前预览 {r['sample_shape']} | 步长 {r['steps']} | 有效点 {finite.size}/{data.size} | {stat}（预览统计）")
        except Exception as e: self.detail.setText('绘图失败：'+str(e)); self.canvas.draw_idle()
    def save(self):
        if self.result is None: self.statusBar().showMessage('请先生成当前图形'); return
        p,_=QFileDialog.getSaveFileName(self,'导出图形',self.name+'.png','PNG (*.png);;PDF (*.pdf);;SVG (*.svg)');
        if p:
            try: self.fig.savefig(p,dpi=180); self.statusBar().showMessage('已保存：'+p)
            except Exception as e: QMessageBox.warning(self,'保存失败',str(e))
    def closeEvent(self,e):
        self.timer.stop(); self.pool.clear(); self.pool.waitForDone(); e.accept()

if __name__=='__main__':
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app=QApplication(sys.argv); app.setStyle('Fusion'); win=Viewer(); win.show()
    if len(sys.argv)>1: win.open_file(os.path.abspath(sys.argv[1]))
    sys.exit(app.exec_())
