# -*- mode: ruby -*-
# vi: set ft=ruby :

Vagrant.configure("2") do |config|
  config.vm.box = "cloud-image/ubuntu-26.04"

  config.vm.synced_folder ".", "/vagrant", type: "rsync"

  config.vm.provision "shell", inline: <<-SHELL
    set -eu
    export DEBIAN_FRONTEND=noninteractive

    apt-get update
    apt-get install -y \
      bpfcc-tools \
      bpftool \
      bpftrace \
      ethtool \
      nmap \
      python3-bpfcc \
      tcpdump

    wget -nv https://github.com/cilium/pwru/releases/latest/download/pwru-linux-amd64.tar.gz -O- | sudo tar -xz -C /usr/local/bin
    curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
  SHELL

  config.vm.provider "libvirt" do |libvirt|
    libvirt.memory = 2048
    libvirt.cpus = 2
  end
end
