# 只读系统连接元数据，不读取进程命令行、游戏内存或应用凭据。
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    $allProcesses = @(Get-Process | Where-Object { $_.ProcessName -match '^(MuMu|Nemu)[a-zA-Z0-9_-]*$' })
    $processes = @($allProcesses | Select-Object -First 128)
    $byId = @{}
    $processRows = @($processes | ForEach-Object {
        $byId[[int]$_.Id] = $_.ProcessName + '.exe'
        @{ process_id = [string]$_.Id; process_name = $_.ProcessName + '.exe' }
    })
    $rows = @()
    if ($processes.Count -gt 0) {
        $rows = @(Get-NetTCPConnection | Where-Object {
            $byId.ContainsKey([int]$_.OwningProcess) -and
            $_.State -in @('Established', 'SynSent', 'SynReceived')
        } | Select-Object -First 257 | ForEach-Object {
            @{
                process_id = [string]$_.OwningProcess
                process_name = $byId[[int]$_.OwningProcess]
                local_address = [string]$_.LocalAddress
                local_port = [int]$_.LocalPort
                remote_address = [string]$_.RemoteAddress
                remote_port = [int]$_.RemotePort
            }
        })
    }
    @{
        processes = $processRows
        connections = @($rows | Select-Object -First 256)
        truncated = ($allProcesses.Count -gt 128 -or $rows.Count -gt 256)
    } | ConvertTo-Json -Depth 4 -Compress
} catch {
    exit 1
}
