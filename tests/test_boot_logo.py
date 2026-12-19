"""Run the actual early-logo driver with simulated OF metadata and MMIO."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import os


class BootLogoTests(unittest.TestCase):
    def test_restore_and_fail_closed(self):
        sdk = Path(os.environ.get("HISTB_SDK_ROOT", Path(__file__).resolve().parents[2] / "HiSTBLinuxV100R005C00SPC060-6.12"))
        source = (sdk / "scripts/kernel612/runtime/hi3798mv200-boot-logo.c").read_text()
        code = source[source.index("#define LOGO_START"):source.index("early_initcall(")]
        preamble = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
#define __init
#define __iomem
#define BIT(x) (1U<<(x))
#define pr_info(...) ((void)0)
#define pr_warn(...) ((void)0)
struct device_node { int unused; } chosen_node, memory_node;
struct reserved_mem { uint64_t base, size; } reservation;
static u32 registers[0x4000];
static bool compatible, protected, reusable, available, chosen;
static const char *mode;
static unsigned writes, reads, mappings;
static bool of_machine_is_compatible(const char *s) { (void)s; return compatible; }
static struct device_node *of_find_node_by_path(const char *s) {
    if (!strcmp(s,"/chosen")) return chosen ? &chosen_node : NULL;
    return available ? &memory_node : NULL;
}
static int of_property_read_string(struct device_node *n,const char *s,const char **v) {
    (void)n;(void)s; *v=mode;return mode?0:-1;
}
static void of_node_put(struct device_node *n) {(void)n;}
static struct reserved_mem *of_reserved_mem_lookup(struct device_node *n) {(void)n;return &reservation;}
static bool of_device_is_available(struct device_node *n) {(void)n;return available;}
static bool of_property_read_bool(struct device_node *n,const char *s) {
    (void)n;return !strcmp(s,"no-map") ? protected : reusable;
}
static void *ioremap(unsigned base,unsigned size) {
    assert(base==0xf8cc0000U&&size==sizeof(registers));mappings++;return registers;
}
static void iounmap(void *p) {assert(p==registers);}
static u32 readl(void *p) {
    assert(p>=(void*)registers&&p<(void*)(registers+0x4000));reads++;return *(u32*)p;
}
static void writel(u32 v,void *p) {
    assert(p==(void*)&registers[0x7000/4]||p==(void*)&registers[0x7004/4]);
    writes++;*(u32*)p=v;
}
'''
        tests = r'''
#define R(off) registers[(0x7000+(off))/4]
static void reset(void) {
    memset(registers,0,sizeof(registers));writes=reads=mappings=0;
    compatible=protected=available=chosen=true;reusable=false;mode="restore-v1";
    reservation.base=LOGO_START;reservation.size=LOGO_SIZE;
    R(0)=R(0xe0)=0x4c008368; /* Actual board ARGB8888 progressive logo. */
    R(0x10)=R(0xe4)=0x3c100000;R(0x1c)=7680/16;
    R(0x20)=R(0xec)=(1079<<12)|1919;R(0x28)=R(0xf0)=1;
}
static void skip(void) {assert(histb_restore_boot_logo()==0);assert(!writes);}
int main(void) {
    reset();assert(!histb_restore_boot_logo());assert(writes==2&&R(0)==(0x4c008368|ENABLE)&&R(4)==1);
    reset();R(0)=R(0xe0)=0x4c008368|ENABLE;skip();
    reset();compatible=false;skip();assert(!reads&&!mappings);
    reset();chosen=false;skip();assert(!mappings);
    reset();mode="reserved-v1";skip();assert(!mappings);
    reset();protected=false;skip();assert(!mappings);
    reset();reusable=true;skip();assert(!mappings);
    reset();available=false;skip();assert(!mappings);
    reset();reservation.base=0;skip();assert(!mappings);
    reset();reservation.size/=2;skip();assert(!mappings);
    reset();R(0x10)=0x20000000;skip();
    reset();R(0x10)=0x3ffff000;skip();
    reset();R(0xe4)=0x20000000;skip();
    reset();R(0x18)=0x20000000;skip();
    reset();R(0xe8)=0x20000000;skip();
    reset();R(0)=R(0xe0)=0x4c008368|BIT(24);skip();
    reset();R(0)=R(0xe0)=0x4c008368|BIT(25);skip();
    reset();R(0)=R(0xe0)=0x4c008368&~BIT(26);skip();
    reset();R(0x28)=0;skip();
    reset();R(0xf0)=0;skip();
    reset();R(0xe0)=1;skip();
    reset();R(0xec)=0;skip();
    reset();R(0x1c)=0;skip();
    reset();registers[0x800/4]=ENABLE;skip();
    reset();registers[0xe80/4]=ENABLE;skip();
    reset();registers[0x7200/4]=ENABLE;skip();
    puts("PASS: reserved logo restore, unchanged default, boundary checks and no-write fallback");
}
'''
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / "test.c").write_text(preamble + code + tests)
            subprocess.run(["gcc", "-Wall", "-Wextra", "-Werror", str(directory / "test.c"),
                            "-o", str(directory / "test")], check=True)
            subprocess.run([str(directory / "test")], check=True)
