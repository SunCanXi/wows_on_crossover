# 战舰世界 macOS 校验绕过工具
## 免责声明
## 该程序完全由 AI 生成。修改游戏文件属于违反用户协议的行为，因此导致的封号与作者无关。请自行决定是否使用。

# 1. 背景
---
游戏主程序 bin/<build>/bin64/WorldOfWarships64.exe 会调用 platform64.dll 导出的  
    int getHostVersionFromWine(char** sysname, char** release);  
向 Wine 询问宿主系统名。当 sysname 里包含 "darwin" 时，游戏判定为 macOS，  
弹出 "unsupported operating system: macOS support has been discontinued" 并退出。  

# 2. 做法
---
把 platform64.dll 中 getHostVersionFromWine 的入口改成跳转到一小段自定义代码，  
让它固定写出：  
    *sysname = "Linux"  
    *release = NULL  
    return 1  
这样游戏会把它当成“Linux 上的 Wine”（这是被允许的环境），不再命中 darwin 分支。  
getWineVersion 保持原样，Wine 相关的其他逻辑不受影响。  

# 3. 用法
---
    python3 patch_platform64.py             # 给当前目录下所有 platform64.dll 打补丁  
    python3 patch_platform64.py --check     # 查看每个文件是否已打补丁  
    python3 patch_platform64.py --restore   # 用 *.orig 备份还原  
    python3 patch_platform64.py 路径...     # 只处理指定文件  

首次打补丁时会把原文件备份为同目录下的 platform64.dll.orig。  
如果游戏更新后校验恢复，重新运行本脚本即可（脚本永远从 .orig 生成补丁版）。  