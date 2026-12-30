# Print the enabled inbound firewall rules that name a port. verify_service.py runs it.
param([Parameter(Mandatory)][string]$Port)
Get-NetFirewallPortFilter | Where-Object LocalPort -contains $Port | Get-NetFirewallRule |
	Where-Object { $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' } |
	ForEach-Object { '{0}: {1} from {2}' -f $_.Action, $_.DisplayName, (($_ | Get-NetFirewallAddressFilter).RemoteAddress -join ', ') }
