static __thread int t_data = 0x7D47A;
static __thread int t_bss;
static __thread char t_big[300];

__attribute__((visibility("default"))) int dlink_tlsmod_bump(void) {
  if (t_data < 0x7D47A || t_bss < 0 || t_big[299] != 0) {
    return -1;
  }
  t_big[299] = 0;
  return ++t_data + ++t_bss;
}

int main(void) {
  return 0;
}
