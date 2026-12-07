$ErrorActionPreference = 'Stop'
$packageUrl = 'https://raw.githubusercontent.com/jianx14/OverField-Mod/4c480fc153c49ee88579eaaf61edd6aa70aa5193/mod.zip'
$packageSize = 17344130
$packageHash = 'CA023007EFA1DE20B4756341CE5F8728F639DFF1615E179C2DD4EEA43D8F14BA'
$stage = $env:OF_MOD_STAGE
$archive = $env:OF_MOD_ARCHIVE

if (!$archive) {
    $archive = Join-Path $stage 'package.zip'
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $request = [Net.HttpWebRequest]::CreateHttp($packageUrl)
        $request.AllowAutoRedirect = $false
        $request.Timeout = 30000
        $request.ReadWriteTimeout = 15000
        $response = $request.GetResponse()
        try {
            if ($response.StatusCode -ne [Net.HttpStatusCode]::OK) { throw 'Download failed.' }
            $inputStream = $response.GetResponseStream()
            $outputStream = [IO.File]::Open($archive, 'CreateNew', 'Write', 'None')
            try {
                $buffer = [byte[]]::new(65536)
                while (($read = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    if ($outputStream.Length + $read -gt $packageSize) { throw 'Unexpected archive size.' }
                    $outputStream.Write($buffer, 0, $read)
                }
            } finally {
                $outputStream.Dispose()
                $inputStream.Dispose()
            }
        } finally {
            $response.Dispose()
        }
    } catch {
        exit 10
    }
}

try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    Add-Type -AssemblyName System.IO.Compression
    try {
        $archiveStream = [IO.File]::Open($archive, 'Open', 'Read', 'Read')
    } catch {
        exit 11
    }
    try {
        if ($archiveStream.Length -ne $packageSize) { exit 11 }
        $hasher = [Security.Cryptography.SHA256]::Create()
        try {
            $hash = [BitConverter]::ToString($hasher.ComputeHash($archiveStream)).Replace('-', '')
            if ($hash -cne $packageHash) { exit 11 }
        } finally {
            $hasher.Dispose()
        }
        $archiveStream.Position = 0
        $zip = [IO.Compression.ZipArchive]::new($archiveStream, [IO.Compression.ZipArchiveMode]::Read, $true)
        try {
            foreach ($name in 'mod.dll', 'Chat.Client.dll') {
                $entries = @($zip.Entries | Where-Object { $_.Name -ceq $name })
                if ($entries.Count -ne 1) { exit 11 }
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entries[0], (Join-Path $stage $name), $false)
            }
        } finally {
            $zip.Dispose()
        }
    } finally {
        $archiveStream.Dispose()
    }
} catch {
    exit 12
}
