param([Parameter(Mandatory=$true)][string]$Path)
$ErrorActionPreference = 'Stop'
if (-not $env:WINDOWS_SIGN_PFX) { return }
$storage = [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::UserKeySet
$cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
    [Convert]::FromBase64String($env:WINDOWS_SIGN_PFX), $env:WINDOWS_SIGN_PASSWORD, $storage)
try {
    $result = Set-AuthenticodeSignature -FilePath $Path -Certificate $cert -HashAlgorithm SHA256 -TimestampServer 'http://timestamp.digicert.com'
    if ($result.Status -ne 'Valid') { throw $result.StatusMessage }
} finally {
    $cert.Dispose()
}
