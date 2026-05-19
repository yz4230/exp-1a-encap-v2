# Experiment of SRv6 Encap Overhead

# Development tips

- Use `uv` for managing packages or running python scripts
- Use a virtual machine defined by Vagrant for testing script which requires root privileges
  - The type of synced folder is "rsync", use `vagrant rsync` to reflect changes
- Use `pwru` for checking where packets are passing through in the kernel

