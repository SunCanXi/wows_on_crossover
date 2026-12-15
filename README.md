# 战舰世界 macOS 校验绕过工具
## ⚠️ 风险警告

本工具会**修改游戏动态库 `platform64.dll`**，具体操作为：将 `getHostVersionFromWine`
函数入口跳转到自定义代码，使游戏将宿主系统识别为 Linux 而非 macOS。

此行为**直接违反 Wargaming 模组政策**中以下条款：
> "任何允许执行第三方代码，改编游戏原始文件、动态库或者嵌入游戏进程的
> 应用程序、模组或脚本。"

根据官方处罚规则，使用禁用模组可能导致：
- 第一次违规：封禁 7 天
- 第二次违规：封禁 30 天
- 第三次违规：永久封禁

**使用本工具即表示你已知悉并自行承担上述风险。作者不对任何账户处罚负责。**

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

# 4. 免责声明
---
本脚本由 AI 辅助生成，作者对其进行了审阅与测试。作者不对脚本的完整性、
安全性或适用性作任何保证。  
本项目采用 MIT 许可证。MIT 许可证的免责条款仅适用于代码本身的使用与分发，  
不构成对违反游戏用户协议行为的许可或豁免。使用者需自行确保其使用行为
符合 Wargaming 的服务条款。