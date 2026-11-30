import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';

interface EChartBoxProps {
  option: echarts.EChartsCoreOption;
  height?: number | string;
  className?: string;
  onClick?: (params: any) => void;
}

export const EChartBox: React.FC<EChartBoxProps> = ({
  option,
  height = 360,
  className = '',
  onClick,
}) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    const inst = echarts.init(ref.current);
    chartRef.current = inst;

    const ro = new ResizeObserver(() => {
      inst.resize();
    });
    ro.observe(ref.current);

    return () => {
      ro.disconnect();
      inst.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const inst = chartRef.current;
    if (!inst) return;
    inst.setOption(option, true);
    inst.off('click');
    if (onClick) {
      inst.on('click', onClick);
    }
  }, [option, onClick]);

  return (
    <div
      ref={ref}
      style={{ height: typeof height === 'number' ? `${height}px` : height }}
      className={`w-full ${className}`}
    />
  );
};
